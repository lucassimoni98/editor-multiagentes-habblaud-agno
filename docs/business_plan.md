# Plano de Negócios e Operação — Gaming Media Studio

> **Unidades de Mídia:** **Leão do Frenético** (Valorant) & **Rei do ARAM** (League of Legends)  
> **Jogador / Talento Principal:** `lucas734` / `lucassimoni`  
> **Modelo Operacional:** Estúdio de mídia gamer automatizado por agentes autônomos com governança *Human-in-the-Loop* (ASKS piscantes).

---

## 1. Visão Executiva

A **Gaming Media Studio** estrutura dois canais independentes de entretenimento gamer como **empresas de mídia enxutas e escaláveis**. Em vez de depender de edição manual esporádica, o estúdio opera uma linha de produção contínua (alimentada pelos clipes brutos gravados durante as partidas) que transforma momentos espontâneos de humor, *rage* alheio, jogadas absurdas e pérolas de chat em ativos prontos para distribuição em **4 plataformas** (TikTok, Instagram Reels, YouTube Shorts e YouTube Horizontal).

O diferencial competitivo está na combinação de:
1. **Curadoria implacável via IA multimodal (Gemini):** elimina o ruído típico de gravações de replay (clipes sem microfone, gravados tarde demais, revisões de cheat ou cliques acidentais).
2. **Identidade visual e editorial forte por canal:** cada canal tem marca, paleta, selo (*badge*), tipografia e voz próprias.
3. **Governança rigorosa:** agentes trabalham continuamente em segundo plano (*heartbeat*), mas **nenhuma publicação, gasto financeiro ou ação destrutiva acontece sem aprovação humana explícita** via Central de Aprovações com alertas piscantes.

---

## 2. Posicionamento das 2 Unidades de Mídia

### 2.1. Leão do Frenético (Valorant)
- **Handle:** `@leaodofrenetico`
- **Jogo / Modo:** Valorant — Modo Frenético (*Swiftplay*)
- **Tagline:** *"Tryhard no modo que ninguém leva a sério."*
- **Proposta de Valor:** Transformar o modo mais caótico e descontraído do Valorant em um palco de comédia brasileira. O humor nasce do contraste entre gente dando *rage* como se valesse vaga no Champions e a zoeira leve no voice/chat do `lucas734` / `lucassimoni`.
- **Identidade Visual (`config/channels.json`):**
  - Paleta: Vermelho Valorant (`#FF4655`), Dourado Leão (`#FFB800`), Ciano Destaque (`#00F5D4`) sobre fundo escuro (`#0F1923`).
  - Selo (*Badge*): `LEÃO DO FRENÉTICO` (🦁).
  - Tipografia: `Anton` (headlines), `Montserrat ExtraBold` (legendas), `Bebas Neue` (badge).

### 2.2. Rei do ARAM (League of Legends)
- **Handle:** `@reidoaram`
- **Jogo / Modo:** League of Legends — ARAM (*Howling Abyss*)
- **Tagline:** *"A coroa é no gelo, a zoeira é no all-chat."*
- **Proposta de Valor:** Celebrar a cultura única do ARAM brasileiro: builds proibidas, *flash* na parede, *pentakill* roubado e provocações criativas no all-chat. Humor ácido, rápido e altamente compartilhável entre jogadores de LoL.
- **Identidade Visual (`config/channels.json`):**
  - Paleta: Ciano Hextech (`#0AC8B9`), Dourado Coroa (`#C89B3C`), Roxo Destaque (`#9B5DE5`) sobre azul abissal (`#091428`).
  - Selo (*Badge*): `REI DO ARAM` (👑).
  - Tipografia: `Anton` (headlines), `Montserrat ExtraBold` (legendas), `Cinzel Bold` (badge).

---

## 3. Linha Editorial e Estratégia Multi-Plataforma

### 3.1. Funil de Curadoria (Triagem Rigorosa)
Todo clipe bruto passa por pré-checagem técnica local (`ffprobe`/`ffmpeg`) e análise multimodal (vídeo + áudio + texto do chat) com os prompts em `config/agent_prompts.json`, recebendo exatamente um dos 5 status:

| Status | Critério | Destino |
| :--- | :--- | :--- |
| `APROVADO` | Jogada engraçada, clutch absurdo, zoeira no chat ou diálogo hilário com áudio audível e contexto completo. | Segue para edição multi-plataforma e thumbnails. |
| `DESCARTADO_SEM_AUDIO` | A piada depende da voz do jogador, mas o microfone não saiu ou está inaudível. | Arquivado/ignorado + registrado em log. |
| `DESCARTADO_ATRASADO` | Replay salvo tarde demais (perdeu o clímax, sobrou tela de morte/loja/menu). | Arquivado/ignorado + registrado em log. |
| `DESCARTADO_CHEAT_REVIEW` | Clipe salvo apenas para revisar kill suspeita/cheat, sem valor de entretenimento. | Arquivado/ignorado + registrado em log. |
| `DESCARTADO_SEM_QUERER` | Gravação acidental (fila, menu, andando sem ação). | Arquivado/ignorado + registrado em log. |

### 3.2. Matriz de Formatos e Plataformas
Cada clipe `APROVADO` é empacotado automaticamente para todas as plataformas alvo com nomenclatura padronizada (`output/<canal>/<plataforma>/`) e `.json` de metadados (título, legenda, hashtags e caminho da thumbnail):

| Plataforma | Formato | Resolução / FPS | Duração Ideal | Estilo de Edição |
| :--- | :---: | :---: | :---: | :--- |
| **TikTok** | Vertical `9:16` | `1080x1920` @ 60fps | 15s – 45s (máx. 60s) | Fundo blur + gameplay central + pop/zoom no chat + legendas dinâmicas queimadas + badge no topo. |
| **Instagram Reels** | Vertical `9:16` | `1080x1920` @ 60fps | 15s – 45s (máx. 90s) | Mesmo padrão vertical, copy adaptado para compartilhamento em DM. |
| **YouTube Shorts** | Vertical `9:16` | `1080x1920` @ 60fps | 15s – 45s (máx. 59s) | Ritmo acelerado com gancho (*hook*) nos primeiros 3 segundos e loop limpo. |
| **YouTube Horizontal** | Horizontal `16:9` | `1920x1080` @ 60fps | Individuais (15s–90s) e **Compilados** (5–12 min) | Tela cheia limpa, zoom pontual na caixa de chat quando há zoeira escrita, legendas estilizadas, badge no canto superior esquerdo e thumbnail `1280x720` de alto contraste (máx. 4 palavras em caixa alta). |

### 3.3. Cadência de Publicação Recomendada
- **Vídeos Curtos (9:16):** 1 a 3 publicações por dia por canal (espelhamento inteligente entre TikTok, Reels e Shorts, respeitando o teto `max_daily_posts_per_channel: 3`).
- **Compilados YouTube (16:9):** 1 a 2 compilados por semana por canal assim que houver acúmulo mínimo de clipes aprovados com tema/energia coesos.

---

## 4. Rotina dos Agentes Autônomos (Operação Contínua)

O estúdio opera em ciclo contínuo via **Heartbeat** (padrão: a cada 15 minutos, configurável em `config/channels.json`), coordenando 4 módulos especializados:

```mermaid
flowchart LR
    A[Google Drive / Raw Clips] --> B[Agente de Ingestao]
    B --> C[Agente de Triagem Gemini]
    C -->|Descartado| D[(SQLite + Excel Logs)]
    C -->|APROVADO| E[Agente de Edicao 9:16 e 16:9]
    E --> F[Gerador de Thumbnails]
    F --> G[Motor de Governanca - Cria ASK]
    G --> H[Central de Aprovacoes - Alerta Piscante]
    H -->|APROVADO Humano| I[Pronto para Publicacao / Execucao]
    H -->|REJEITADO Humano| D
```

1. **Agente de Ingestão (`drive_sync.py`):**
   - Monitora a pasta do Google Drive e a pasta local `data/raw_clips/`.
   - Calcula hash/ID de cada arquivo para impedir reprocessamento duplicado.
2. **Agente de Análise Multimodal (`clip_analyzer.py`):**
   - Executa validação técnica (`ffprobe`) para filtrar arquivos corrompidos ou sem faixa de áudio.
   - Envia clipes válidos ao Gemini usando `config/agent_prompts.json` (`clip_triage_and_script`).
   - Gera o manifesto `data/triagem.json` com timestamps exatos, legendas, momentos de zoom no chat, frame da thumbnail e copy por plataforma.
3. **Agente de Edição e Thumbnails (`video_editor.py` + `thumb_generator.py`):**
   - Consome `data/triagem.json` e `config/channels.json`.
   - Renderiza os cortes 9:16 e 16:9 (e compilados quando elegível), queima legendas ASS/SRT e aplica o selo visual do canal.
   - Extrai o frame de maior impacto e gera thumbnails `1280x720` e `1080x1920`.
4. **Agente Orquestrador e Auditoria (`heartbeat.py` + `approvals.py` + `logger_db.py`):**
   - Executa o pulso periódico, acompanha o custo estimado de API em relação ao orçamento mensal (`$25.00 USD`, alerta em 80%) e cria `ASKS` pendentes na Central de Aprovações (`customtkinter`).
   - Persiste cada execução, triagem, corte, heartbeat e `ASK` no banco SQLite (`data/studio_logs.db`) e regenera automaticamente o espelho em Excel (`data/studio_logs.xlsx`).

---

## 5. Matriz de Governança (Autônomo vs. ASK de Aprovação Humana)

### 5.1. Princípio de Imutabilidade Absoluta dos Clipes Originais (Regra Inviolável)
> **REGRA INVIOLÁVEL — READ-ONLY SOBRE ORIGINAIS:** Nenhum agente, script, pipeline de edição ou rotina de heartbeat tem permissão para **modificar, renomear, mover ou apagar** arquivos originais no Google Drive (`1sOSeMCUvNx67Npfaz0O_wjlh_PABnpZG`) nem na cópia local em `data/raw_clips/`.
> - Todo acesso a `data/raw_clips/` é estritamente **somente leitura (Read-Only)**.
> - Toda edição, corte, legenda, compilado, metadado e thumbnail gera **exclusivamente arquivos novos** dentro de `output/<canal>/<plataforma>/`.
> - Os clipes brutos originais funcionam como acervo permanente (*vault*) do estúdio, permitindo reedições futuras sem perda de qualidade.

### 5.2. Matriz de Autonomia vs. ASK Piscante
A regra de ouro do estúdio é: **produção é autônoma (e não-destrutiva); exposição pública, dinheiro e ações destrutivas exigem aprovação humana explícita.**

| Ação / Evento | Modo | Categoria de ASK | Comportamento do Sistema |
| :--- | :---: | :---: | :--- |
| Baixar novos clipes do Google Drive | **Autônomo** | — | Executa no heartbeat e registra hash no SQLite. |
| Pré-checagem técnica (`ffprobe`) e triagem Gemini dentro do orçamento | **Autônomo** | — | Classifica clipes e salva `data/triagem.json`. |
| Editar vídeos (9:16, 16:9, compilados) e gerar thumbnails | **Autônomo** | — | Salva entregas em `output/` com metadados prontos. |
| Atualizar SQLite e sobrescrever relatório Excel de logs | **Autônomo** | — | Executa ao fim de cada ciclo para rastreabilidade total. |
| **Publicar vídeo em TikTok, Reels, Shorts ou YouTube** | **BLOQUEADO (ASK)** | `POST_PUBLICACAO` | Cria `ASK` `PENDENTE`, aciona alerta piscante na UI com prévia de canal, plataforma, título, vídeo e thumb. |
| **Ultrapassar alerta de orçamento de API (80%) ou impulsionar/ads** | **BLOQUEADO (ASK)** | `CUSTO_FINANCEIRO` | Pausa chamadas pagas adicionais e pisca alerta com custo estimado até liberação humana. |
| **Deletar clipes brutos, limpar outputs ou alterar config crítica** | **BLOQUEADO (ASK)** | `ACAO_CRITICA` | Bloqueia execução destrutiva até confirmação explícita na Central de Aprovações. |

### Fluxo de Auditoria de ASKS
- Todo `ASK` nasce com status `PENDENTE` na tabela `asks_aprovacao` do SQLite.
- Enquanto houver ao menos 1 `ASK` `PENDENTE`, a Central de Aprovações exibe **banner e indicadores piscantes (vermelho/âmbar)** e pode disparar notificação nativa do macOS.
- A decisão humana (`APROVADO` ou `REJEITADO`) grava timestamp, justificativa/observação e fica espelhada no Excel de auditoria.

---

## 6. KPIs, Metas e Monetização

### 6.1. KPIs Operacionais (Saúde do Estúdio)
- **Taxa de Aproveitamento de Clipes:** % de clipes brutos classificados como `APROVADO` (meta inicial: 25%–40%; monitorar quedas por problemas de microfone).
- **Taxa de Descarte por `DESCARTADO_SEM_AUDIO`:** indicador direto de falha de setup de gravação (meta: < 10%).
- **Custo Médio de IA por Clipe Aprovado:** manter abaixo de `$0.05 USD` usando pré-filtro local com `ffprobe` antes de chamar o Gemini.
- **SLA de Produção:** tempo entre entrada do clipe no Drive e geração do `ASK` pronto para postagem (meta: < 30 minutos).

### 6.2. KPIs de Audiência e Crescimento (Por Canal)
- **Retenção nos 3 Primeiros Segundos (Hook Rate):** meta >= 70% em Shorts/Reels/TikTok.
- **Taxa de Conclusão (Average Percentage Viewed):** meta >= 85% em vídeos curtos (< 35s) e >= 45% em compilados horizontais.
- **CTR de Thumbnail (YouTube Horizontal):** meta >= 6.5% (testando variações A/B geradas pelo prompt `copy_and_thumbnail_generator`).
- **Taxa de Compartilhamento (Shares / Views):** principal termômetro de humor real (meta >= 1.5% no TikTok/Reels).

### 6.3. Roadmap de 90 Dias e Monetização
1. **Dias 1–30 (Validação e Cadência):** calibrar a precisão da triagem Gemini, padronizar o estilo de legendas/zoom no chat e manter constância diária nos dois canais.
2. **Dias 31–60 (Otimização por Dados):** cruzar os maiores picos de retenção e compartilhamento por tipo de zoeira (chat vs. voice vs. clutch) e ajustar templates de título e thumbnail.
3. **Dias 61–90 (Escala e Receita):** ativar monetização nativa (YouTube Partner Program via compilados 16:9 + Shorts, TikTok Creator Rewards) e estruturar mídia kit conjunto das duas propriedades (**Leão do Frenético** + **Rei do ARAM**) para parcerias com marcas de periféricos, energia e serviços gamer.
