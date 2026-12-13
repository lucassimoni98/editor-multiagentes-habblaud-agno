"""Suíte de testes End-to-End (E2E) e validação de contratos do Gaming Media Studio.

Cobertura:
1. Validação estrutural e de contratos entre `config/channels.json` e `config/agent_prompts.json`.
2. Persistência SQLite (`StudioLoggerDB`) + exportação automática de todas as abas para Excel.
3. Ingestão local (`DriveSyncService`) e pré-checagem técnica (`ClipAnalyzer`) com imutabilidade dos originais.
4. Pipeline de edição multi-plataforma (`VideoEditor`) e thumbnails (`ThumbnailGenerator`) com vídeo sintético FFmpeg.
5. Motor de governança (`ApprovalManager`) e ciclo de `HeartbeatOrchestrator` (bloqueio, aprovação e rejeição de ASKs).
6. Compilação, importação limpa de todos os módulos (incluindo `src/agents/` se presente) e CLI `run_studio.py`.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List

import openpyxl
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _encontrar_ffmpeg() -> str:
    """Retorna o caminho do binário ffmpeg se disponível, ou string vazia."""
    encontrado = shutil.which("ffmpeg")
    if encontrado:
        return encontrado
    for candidato in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"):
        if Path(candidato).is_file():
            return candidato
    return ""


def _sha256_arquivo(caminho: Path) -> str:
    """Calcula hash SHA-256 de um arquivo para validar imutabilidade."""
    h = hashlib.sha256()
    with caminho.open("rb") as fh:
        for bloco in iter(lambda: fh.read(65536), b""):
            h.update(bloco)
    return h.hexdigest()


def _gerar_video_sintetico(
    destino: Path,
    duracao_seg: float = 3.0,
    largura: int = 1280,
    altura: int = 720,
    com_audio: bool = True,
    mudo: bool = False,
) -> Path:
    """Gera um vídeo MP4 sintético curto usando FFmpeg para testes E2E."""
    ffmpeg_bin = _encontrar_ffmpeg()
    if not ffmpeg_bin:
        raise RuntimeError("FFmpeg não disponível no ambiente.")

    cmd: List[str] = [
        ffmpeg_bin,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size={largura}x{altura}:rate=30:duration={duracao_seg}",
    ]
    if com_audio:
        fonte_audio = (
            f"anullsrc=r=44100:cl=stereo:d={duracao_seg}"
            if mudo
            else f"sine=frequency=440:sample_rate=44100:duration={duracao_seg}"
        )
        cmd.extend(["-f", "lavfi", "-i", fonte_audio])
        cmd.extend(
            [
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-shortest",
                str(destino),
            ]
        )
    else:
        cmd.extend(
            [
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-an",
                str(destino),
            ]
        )

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not destino.exists():
        raise RuntimeError(f"Falha ao gerar vídeo sintético: {proc.stderr[-400:]}")
    return destino


class TestConfiguracoesEContratos(unittest.TestCase):
    """Valida `config/channels.json`, `config/agent_prompts.json` e arquivos de base."""

    def test_channels_json_valido_e_completo(self) -> None:
        caminho = PROJECT_ROOT / "config" / "channels.json"
        self.assertTrue(caminho.exists(), "config/channels.json não encontrado")
        cfg = json.loads(caminho.read_text(encoding="utf-8"))

        # Nicks obrigatórios
        self.assertIn("lucas734", cfg["player_nicks"])
        self.assertIn("lucassimoni", cfg["player_nicks"])

        # Governança obrigatória
        gov = cfg["governance"]
        self.assertFalse(gov["auto_publish_enabled"])
        for cat in ("POST_PUBLICACAO", "CUSTO_FINANCEIRO", "ACAO_CRITICA"):
            self.assertIn(cat, gov["ask_required_categories"])
        self.assertGreater(gov["monthly_api_budget_usd"], 0)

        # Plataformas obrigatórias (9:16 e 16:9)
        platforms = cfg["platforms"]
        for p_vertical in ("tiktok", "instagram_reels", "youtube_shorts"):
            self.assertIn(p_vertical, platforms)
            self.assertEqual(platforms[p_vertical]["aspect_ratio"], "9:16")
            self.assertEqual(platforms[p_vertical]["width"], 1080)
            self.assertEqual(platforms[p_vertical]["height"], 1920)
            self.assertEqual(platforms[p_vertical]["thumbnail_size"], {"width": 1080, "height": 1920})

        self.assertIn("youtube_horizontal", platforms)
        yt_h = platforms["youtube_horizontal"]
        self.assertEqual(yt_h["aspect_ratio"], "16:9")
        self.assertEqual(yt_h["width"], 1920)
        self.assertEqual(yt_h["height"], 1080)
        self.assertTrue(yt_h["supports_compilation"])
        self.assertEqual(yt_h["thumbnail_size"], {"width": 1280, "height": 720})

        # Canais obrigatórios
        hex_re = re.compile(r"^#[0-9A-Fa-f]{6}$")
        channels = cfg["channels"]
        self.assertIn("leao_do_frenetico", channels)
        self.assertIn("rei_do_aram", channels)
        self.assertEqual(channels["leao_do_frenetico"]["game"], "valorant")
        self.assertEqual(channels["rei_do_aram"]["game"], "lol")

        for canal_id, canal in channels.items():
            self.assertEqual(canal["id"], canal_id)
            self.assertTrue(canal["badge_text"])
            for cor_nome, cor_val in canal["palette"].items():
                self.assertRegex(
                    cor_val,
                    hex_re,
                    f"Cor hex inválida em {canal_id}.palette.{cor_nome}: {cor_val}",
                )
            chat_reg = canal["chat_region_norm"]
            for campo in ("x", "y", "w", "h"):
                self.assertGreaterEqual(chat_reg[campo], 0.0)
                self.assertLessEqual(chat_reg[campo], 1.0)
            for plat in platforms:
                self.assertIn(plat, canal["hashtags"])
                self.assertGreater(len(canal["hashtags"][plat]), 0)

    def test_agent_prompts_json_valido_e_alinhado(self) -> None:
        prompts_path = PROJECT_ROOT / "config" / "agent_prompts.json"
        channels_path = PROJECT_ROOT / "config" / "channels.json"
        self.assertTrue(prompts_path.exists(), "config/agent_prompts.json não encontrado")

        prompts_cfg = json.loads(prompts_path.read_text(encoding="utf-8"))
        channels_cfg = json.loads(channels_path.read_text(encoding="utf-8"))

        self.assertEqual(prompts_cfg.get("default_model"), "gemini-3.5-flash-lite")

        status_esperados = {
            "APROVADO",
            "DESCARTADO_SEM_AUDIO",
            "DESCARTADO_ATRASADO",
            "DESCARTADO_CHEAT_REVIEW",
            "DESCARTADO_SEM_QUERER",
        }
        self.assertEqual(set(prompts_cfg["valid_statuses"]), status_esperados)

        # Alinhamento game_to_channel com channels.json
        for game, channel_id in prompts_cfg["game_to_channel"].items():
            self.assertIn(channel_id, channels_cfg["channels"])
            self.assertEqual(channels_cfg["channels"][channel_id]["game"], game)

        # Prompts obrigatórios
        prompts = prompts_cfg["prompts"]
        for nome in (
            "clip_triage_and_script",
            "editing_script_refinement",
            "copy_and_thumbnail_generator",
        ):
            self.assertIn(nome, prompts)
            self.assertTrue(prompts[nome].get("system_instruction"))
            self.assertTrue(prompts[nome].get("user_prompt_template"))
            self.assertIsInstance(prompts[nome].get("response_schema"), dict)

        # Enum de status no response_schema do prompt principal
        schema_status = prompts["clip_triage_and_script"]["response_schema"]["properties"]["status"]["enum"]
        self.assertEqual(set(schema_status), status_esperados)

    def test_arquivos_projeto_base_e_seguranca(self) -> None:
        self.assertTrue((PROJECT_ROOT / "requirements.txt").exists())
        req_txt = (PROJECT_ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("agno", req_txt.lower())

        self.assertTrue((PROJECT_ROOT / ".env.example").exists())
        env_path = PROJECT_ROOT / ".env"
        self.assertTrue(env_path.exists(), ".env deve existir na raiz")
        env_txt = env_path.read_text(encoding="utf-8")
        self.assertIn("GEMINI_API_KEY=", env_txt)
        self.assertIn("1sOSeMCUvNx67Npfaz0O_wjlh_PABnpZG", env_txt)

        self.assertTrue((PROJECT_ROOT / "docs" / "business_plan.md").exists())
        self.assertTrue((PROJECT_ROOT / "docs" / "architecture_archify.md").exists())
        arch_html = PROJECT_ROOT / "docs" / "archify_overview.html"
        self.assertTrue(arch_html.exists())
        self.assertIn("<html", arch_html.read_text(encoding="utf-8").lower())

        gitignore = PROJECT_ROOT / ".gitignore"
        self.assertTrue(gitignore.exists(), ".gitignore deve existir")
        gitignore_txt = gitignore.read_text(encoding="utf-8")
        self.assertIn(".env", gitignore_txt)
        self.assertIn("raw_clips", gitignore_txt)
        self.assertIn(".venv", gitignore_txt)

        # Artefatos de inicialização, Docker e documentação
        init_sh = PROJECT_ROOT / "init_studio.sh"
        self.assertTrue(init_sh.exists(), "init_studio.sh deve existir")
        proc_sh = subprocess.run(["bash", "-n", str(init_sh)], capture_output=True, text=True, check=False)
        self.assertEqual(proc_sh.returncode, 0, f"Erro de sintaxe em init_studio.sh: {proc_sh.stderr}")

        dockerfile = PROJECT_ROOT / "Dockerfile"
        self.assertTrue(dockerfile.exists(), "Dockerfile deve existir")
        dockerfile_txt = dockerfile.read_text(encoding="utf-8")
        self.assertIn("ffmpeg", dockerfile_txt)
        self.assertNotIn("COPY .env", dockerfile_txt)

        dockerignore = PROJECT_ROOT / ".dockerignore"
        self.assertTrue(dockerignore.exists(), ".dockerignore deve existir")
        self.assertIn(".env", dockerignore.read_text(encoding="utf-8"))

        compose = PROJECT_ROOT / "docker-compose.yml"
        self.assertTrue(compose.exists(), "docker-compose.yml deve existir")
        compose_txt = compose.read_text(encoding="utf-8")
        self.assertIn("studio-daemon", compose_txt)
        self.assertIn("agno-playground", compose_txt)
        self.assertIn("7777:7777", compose_txt)
        self.assertIn("habblaud-office", compose_txt)
        self.assertIn("4747:4747", compose_txt)

        self.assertTrue((PROJECT_ROOT / "README.md").exists(), "README.md deve existir")


class TestStorageSQLiteEExcel(unittest.TestCase):
    """Valida `StudioLoggerDB` (SQLite + exportação automática para Excel com 5 abas)."""

    def test_crud_completo_e_exportacao_excel(self) -> None:
        from src.storage.logger_db import StudioLoggerDB

        with tempfile.TemporaryDirectory(prefix="gms_db_test_") as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "studio_logs.db"
            excel_path = tmp_path / "studio_logs.xlsx"

            db = StudioLoggerDB(db_path=db_path, excel_path=excel_path, auto_export=True)

            # 1. execucoes
            exec_uid = db.registrar_execucao(
                modulo="verifier.e2e",
                acao="TESTE_CRUD",
                status="EM_ANDAMENTO",
                origem="teste_unitario",
                destino="sqlite",
                destinatario="verifier",
                detalhes={"passo": 1},
            )
            self.assertTrue(db.finalizar_execucao(exec_uid, status="CONCLUIDO", detalhes={"ok": True}))

            # 2. clipes_analisados
            clip_id = db.registrar_clipe_analisado(
                {
                    "clip_id": "clip_teste_001",
                    "file_hash": "hash_abc_123",
                    "arquivo_nome": "VALORANT_teste.mp4",
                    "arquivo_caminho": str(tmp_path / "VALORANT_teste.mp4"),
                    "drive_file_id": "drive_id_001",
                    "duracao_seg": 28.5,
                    "audio_rms_db": -16.2,
                    "tem_audio_valido": True,
                    "status_triagem": "APROVADO",
                    "jogo": "valorant",
                    "canal_id": "leao_do_frenetico",
                    "score_zoeira": 92,
                    "resumo_jogada": "Clutch absurdo no Frenético",
                    "custo_estimado_usd": 0.015,
                }
            )
            self.assertEqual(clip_id, "clip_teste_001")
            self.assertTrue(db.clipe_ja_processado(file_hash="hash_abc_123"))
            self.assertTrue(db.clipe_ja_processado(drive_file_id="drive_id_001"))
            self.assertFalse(db.clipe_ja_processado(file_hash="inexistente"))
            self.assertEqual(len(db.listar_clipes_analisados(status_triagem="APROVADO")), 1)
            self.assertAlmostEqual(db.obter_custo_total_usd(), 0.015, places=4)

            # 3. cortes_gerados
            corte_row_id = db.registrar_corte_gerado(
                {
                    "clip_id": clip_id,
                    "canal_id": "leao_do_frenetico",
                    "plataforma": "tiktok",
                    "formato": "9:16",
                    "tipo_video": "individual",
                    "arquivo_video": str(tmp_path / "out.mp4"),
                    "arquivo_thumb": str(tmp_path / "out_thumb.png"),
                    "arquivo_metadata": str(tmp_path / "out.json"),
                    "titulo": "CLUTCH NO FRENÉTICO",
                    "duracao_seg": 18.0,
                    "status": "PRONTO",
                }
            )
            self.assertGreater(corte_row_id, 0)
            self.assertEqual(len(db.listar_cortes_gerados(canal_id="leao_do_frenetico")), 1)

            # 4. heartbeats
            ciclo_id = db.registrar_heartbeat(
                {
                    "ciclo_id": "hb_teste_001",
                    "status": "OK",
                    "novos_clipes": 1,
                    "aprovados": 1,
                    "cortes_criados": 1,
                    "asks_pendentes": 1,
                    "custo_acumulado_usd": 0.015,
                    "mensagem": "Ciclo E2E OK",
                }
            )
            self.assertEqual(ciclo_id, "hb_teste_001")
            self.assertEqual(len(db.listar_heartbeats(limit=10)), 1)

            # 5. asks_aprovacao
            ask_uid = db.criar_ask(
                {
                    "categoria": "POST_PUBLICACAO",
                    "canal_id": "leao_do_frenetico",
                    "plataforma": "tiktok",
                    "titulo": "Publicar clipe no TikTok",
                    "descricao": "Aguardando aprovação humana",
                    "custo_estimado_usd": 0.0,
                    "caminho_midia": str(tmp_path / "out.mp4"),
                    "caminho_thumb": str(tmp_path / "out_thumb.png"),
                }
            )
            ask = db.obter_ask(ask_uid)
            self.assertIsNotNone(ask)
            assert ask is not None
            self.assertEqual(ask["status"], "PENDENTE")
            self.assertTrue(db.atualizar_status_ask(ask_uid, "APROVADO", decidido_por="lucas734"))
            ask_atualizado = db.obter_ask(ask_uid)
            assert ask_atualizado is not None
            self.assertEqual(ask_atualizado["status"], "APROVADO")

            # Validação do Excel gerado automaticamente com todas as 5 abas
            self.assertTrue(excel_path.exists(), "studio_logs.xlsx não foi exportado")
            wb = openpyxl.load_workbook(excel_path)
            abas_esperadas = {
                "execucoes",
                "clipes_analisados",
                "cortes_gerados",
                "heartbeats",
                "asks_aprovacao",
            }
            self.assertEqual(set(wb.sheetnames), abas_esperadas)
            for aba in abas_esperadas:
                ws = wb[aba]
                # Cabeçalho + pelo menos 1 linha de dado
                self.assertGreaterEqual(ws.max_row, 2, f"Aba '{aba}' sem registros no Excel")
            wb.close()


class TestIngestaoEPreChecagemImutavel(unittest.TestCase):
    """Valida DriveSyncService (modo local) e pré-checagem técnica do ClipAnalyzer."""

    @unittest.skipUnless(bool(_encontrar_ffmpeg()), "FFmpeg não disponível")
    def test_drive_sync_local_e_pre_checagem_audio_sem_alterar_originais(self) -> None:
        from src.analysis.clip_analyzer import ClipAnalyzer, inspecionar_video_local
        from src.ingestion.drive_sync import DriveSyncService
        from src.storage.logger_db import StudioLoggerDB

        with tempfile.TemporaryDirectory(prefix="gms_ingest_test_") as tmp:
            tmp_path = Path(tmp)
            raw_dir = tmp_path / "raw_clips"
            raw_dir.mkdir(parents=True, exist_ok=True)

            clipe_com_audio = _gerar_video_sintetico(
                raw_dir / "VALORANT_com_audio.mp4", duracao_seg=2.5, com_audio=True, mudo=False
            )
            clipe_mudo = _gerar_video_sintetico(
                raw_dir / "VALORANT_mudo.mp4", duracao_seg=2.5, com_audio=True, mudo=True
            )

            hash_audio_antes = _sha256_arquivo(clipe_com_audio)
            hash_mudo_antes = _sha256_arquivo(clipe_mudo)

            db = StudioLoggerDB(
                db_path=tmp_path / "logs.db",
                excel_path=tmp_path / "logs.xlsx",
                auto_export=True,
            )
            sync = DriveSyncService(
                raw_clips_dir=raw_dir,
                logger_db=db,
            )
            res = sync.sincronizar(usar_drive=False)
            self.assertEqual(len(res.novos_clipes), 2)

            # Pré-checagem técnica local (FFprobe + FFmpeg volumedetect)
            check_audio = inspecionar_video_local(clipe_com_audio)
            self.assertTrue(check_audio.valido)
            self.assertTrue(check_audio.tem_audio_valido)

            check_mudo = inspecionar_video_local(clipe_mudo)
            self.assertFalse(check_mudo.tem_audio_valido)

            # Clipe mudo é descartado localmente como DESCARTADO_SEM_AUDIO sem gastar API
            analyzer = ClipAnalyzer(
                logger_db=db,
                triagem_path=tmp_path / "triagem.json",
                api_key="",  # sem chave para validar pré-checagem local
            )
            manifesto_mudo = analyzer.analisar_clipe(clipe_mudo)
            self.assertEqual(manifesto_mudo["status_triagem"], "DESCARTADO_SEM_AUDIO")

            # Imutabilidade absoluta dos clipes originais
            self.assertEqual(_sha256_arquivo(clipe_com_audio), hash_audio_antes)
            self.assertEqual(_sha256_arquivo(clipe_mudo), hash_mudo_antes)


class TestEdicaoMultiPlataformaEThumbnails(unittest.TestCase):
    """Valida VideoEditor + ThumbnailGenerator com vídeo sintético gerado via FFmpeg."""

    @unittest.skipUnless(bool(_encontrar_ffmpeg()), "FFmpeg não disponível")
    def test_pipeline_edicao_9_16_16_9_compilado_e_thumbs(self) -> None:
        from src.editing.video_editor import VideoEditor, obter_info_video
        from src.storage.logger_db import StudioLoggerDB

        with tempfile.TemporaryDirectory(prefix="gms_editor_test_") as tmp:
            tmp_path = Path(tmp)
            raw_dir = tmp_path / "raw_clips"
            output_dir = tmp_path / "output"
            raw_dir.mkdir(parents=True, exist_ok=True)

            video_val_1 = _gerar_video_sintetico(raw_dir / "val_clip_1.mp4", duracao_seg=3.5)
            video_val_2 = _gerar_video_sintetico(raw_dir / "val_clip_2.mp4", duracao_seg=3.5)
            video_lol_1 = _gerar_video_sintetico(raw_dir / "lol_clip_1.mp4", duracao_seg=3.5)

            hashes_antes = {
                video_val_1: _sha256_arquivo(video_val_1),
                video_val_2: _sha256_arquivo(video_val_2),
                video_lol_1: _sha256_arquivo(video_lol_1),
            }

            triagem_path = tmp_path / "triagem.json"
            clipes_aprovados = [
                {
                    "clip_id": "clip_val_001",
                    "arquivo_nome": video_val_1.name,
                    "arquivo_caminho": str(video_val_1),
                    "status_triagem": "APROVADO",
                    "jogo": "valorant",
                    "canal_id": "leao_do_frenetico",
                    "score_zoeira": 95,
                    "resumo_jogada": "Rage no modo Frenético",
                    "corte": {"inicio_seg": 0.2, "fim_seg": 2.4},
                    "legendas": [
                        {
                            "inicio_seg": 0.3,
                            "fim_seg": 1.3,
                            "texto": "O CARA DEU RAGE NO FRENÉTICO",
                            "destaque": True,
                            "falante": "lucas734",
                        }
                    ],
                    "zooms_chat": [
                        {
                            "inicio_seg": 1.0,
                            "fim_seg": 2.0,
                            "regiao": "bottom_left",
                            "motivo": "Zoeira no chat",
                            "texto_chat": "diff de frenético",
                        }
                    ],
                    "thumbnail": {
                        "timestamp_seg": 1.2,
                        "texto_principal": "RAGE NO FRENÉTICO",
                        "subtexto": "lucas734",
                    },
                    "metadados_post": {
                        "titulo_youtube": "O cara deu RAGE no Frenético",
                        "titulo_curto": "Rage no Frenético",
                        "legenda_post": "Ninguém tanka o Leão do Frenético",
                        "hashtags": ["#valorant", "#leaodofrenetico"],
                    },
                },
                {
                    "clip_id": "clip_val_002",
                    "arquivo_nome": video_val_2.name,
                    "arquivo_caminho": str(video_val_2),
                    "status_triagem": "APROVADO",
                    "jogo": "valorant",
                    "canal_id": "leao_do_frenetico",
                    "score_zoeira": 88,
                    "resumo_jogada": "Clutch de faca no Frenético",
                    "corte": {"inicio_seg": 0.3, "fim_seg": 2.3},
                    "legendas": [],
                    "zooms_chat": [],
                    "thumbnail": {
                        "timestamp_seg": 1.0,
                        "texto_principal": "CLUTCH DE FACA",
                    },
                    "metadados_post": {
                        "titulo_youtube": "Clutch absurdo de faca",
                        "titulo_curto": "Clutch de faca",
                        "legenda_post": "Modo da zoeira dominado",
                        "hashtags": ["#valorant"],
                    },
                },
                {
                    "clip_id": "clip_lol_001",
                    "arquivo_nome": video_lol_1.name,
                    "arquivo_caminho": str(video_lol_1),
                    "status_triagem": "APROVADO",
                    "jogo": "lol",
                    "canal_id": "rei_do_aram",
                    "score_zoeira": 91,
                    "resumo_jogada": "All-chat do ARAM pegando fogo",
                    "corte": {"inicio_seg": 0.2, "fim_seg": 2.4},
                    "legendas": [
                        {
                            "inicio_seg": 0.4,
                            "fim_seg": 1.6,
                            "texto": "FLASH NA PAREDE DO ARAM",
                            "destaque": True,
                            "falante": "lucassimoni",
                        }
                    ],
                    "zooms_chat": [
                        {
                            "inicio_seg": 0.8,
                            "fim_seg": 1.8,
                            "regiao": "bottom_left",
                            "motivo": "All-chat",
                            "texto_chat": "kk flashou parede",
                        }
                    ],
                    "thumbnail": {
                        "timestamp_seg": 1.1,
                        "texto_principal": "ALL CHAT PEGOU FOGO",
                    },
                    "metadados_post": {
                        "titulo_youtube": "All-chat do ARAM não perdoa",
                        "titulo_curto": "All-chat ARAM",
                        "legenda_post": "Coroa no gelo, zoeira no chat",
                        "hashtags": ["#lol", "#reidoaram"],
                    },
                },
            ]
            triagem_path.write_text(
                json.dumps({"aprovados": clipes_aprovados, "clipes": clipes_aprovados}, ensure_ascii=False),
                encoding="utf-8",
            )

            db = StudioLoggerDB(
                db_path=tmp_path / "studio_logs.db",
                excel_path=tmp_path / "studio_logs.xlsx",
                auto_export=True,
            )
            editor = VideoEditor(
                output_dir=output_dir,
                logger_db=db,
                use_logger_db=True,
                fast_preset="ultrafast",
            )
            res = editor.processar_triagem(
                triagem_path=triagem_path,
                plataformas=["tiktok", "instagram_reels", "youtube_shorts", "youtube_horizontal"],
                gerar_compilado=True,
            )

            # 3 clipes * 4 plataformas = 12 cortes individuais + 1 compilado (leao_do_frenetico tem 2 clipes)
            self.assertEqual(len(res["cortes_gerados"]), 12)
            self.assertEqual(len(res["compilados_gerados"]), 1)

            # Validar dimensões reais dos vídeos, metadados JSON e thumbnails PIL
            for corte in res["cortes_gerados"]:
                vid_path = Path(corte["arquivo_video"])
                thumb_path = Path(corte["arquivo_thumb"])
                meta_path = Path(corte["arquivo_metadata"])

                self.assertTrue(vid_path.exists(), f"Vídeo ausente: {vid_path}")
                self.assertTrue(thumb_path.exists(), f"Thumb ausente: {thumb_path}")
                self.assertTrue(meta_path.exists(), f"Metadata ausente: {meta_path}")

                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                self.assertTrue(meta.get("titulo"))
                self.assertIsInstance(meta.get("hashtags"), list)
                self.assertTrue(meta.get("arquivo_thumb"))

                info = obter_info_video(vid_path)
                with Image.open(thumb_path) as img:
                    thumb_size = img.size

                if corte["formato"] == "9:16":
                    self.assertEqual((info["width"], info["height"]), (1080, 1920))
                    self.assertEqual(thumb_size, (1080, 1920))
                else:
                    self.assertEqual((info["width"], info["height"]), (1920, 1080))
                    self.assertEqual(thumb_size, (1280, 720))

            # Validar compilado 16:9
            comp = res["compilados_gerados"][0]
            comp_vid = Path(comp["arquivo_video"])
            self.assertTrue(comp_vid.exists())
            comp_info = obter_info_video(comp_vid)
            self.assertEqual((comp_info["width"], comp_info["height"]), (1920, 1080))

            # Validar registro no SQLite e Excel
            cortes_db = db.listar_cortes_gerados()
            self.assertEqual(len(cortes_db), 13)
            self.assertTrue((tmp_path / "studio_logs.xlsx").exists())

            # Imutabilidade absoluta dos originais após edição
            for original, hash_orig in hashes_antes.items():
                self.assertEqual(_sha256_arquivo(original), hash_orig)


class TestGovernancaHeartbeatEAsks(unittest.TestCase):
    """Valida ApprovalManager (bloqueio/aprovação/rejeição/orçamento) e HeartbeatOrchestrator."""

    def test_bloqueio_aprovacao_rejeicao_e_orcamento_asks(self) -> None:
        from src.orchestrator.approvals import (
            AcaoBloqueadaPorGovernancaError,
            ApprovalManager,
        )
        from src.storage.logger_db import StudioLoggerDB

        with tempfile.TemporaryDirectory(prefix="gms_gov_test_") as tmp:
            tmp_path = Path(tmp)
            db = StudioLoggerDB(
                db_path=tmp_path / "logs.db",
                excel_path=tmp_path / "logs.xlsx",
                auto_export=True,
            )
            gov = ApprovalManager(db=db)

            # 1. Ação crítica / publicação / financeira DEVE ser bloqueada sem ASK aprovado
            executou = {"post": False, "custo": False, "critica": False}

            res_post = gov.executar_com_governanca(
                categoria="POST_PUBLICACAO",
                titulo="Publicar vídeo no TikTok",
                callback=lambda: executou.__setitem__("post", True),
                canal_id="leao_do_frenetico",
                plataforma="tiktok",
                caminho_midia="/tmp/video.mp4",
            )
            self.assertFalse(res_post["executado"])
            self.assertTrue(res_post["bloqueado"])
            self.assertFalse(executou["post"])
            ask_post_uid = res_post["ask_uid"]

            # Tentar executar novamente enquanto PENDENTE com raise_on_block=True deve lançar exceção
            with self.assertRaises(AcaoBloqueadaPorGovernancaError):
                gov.executar_com_governanca(
                    categoria="POST_PUBLICACAO",
                    titulo="Publicar vídeo no TikTok",
                    callback=lambda: executou.__setitem__("post", True),
                    ask_uid=ask_post_uid,
                    raise_on_block=True,
                )
            self.assertFalse(executou["post"])

            # 2. Aprovação explícita libera a execução
            ask_aprovado = gov.aprovar_ask(ask_post_uid, decidido_por="lucas734", observacao="Post liberado")
            self.assertEqual(ask_aprovado["status"], "APROVADO")

            res_post_ok = gov.executar_com_governanca(
                categoria="POST_PUBLICACAO",
                titulo="Publicar vídeo no TikTok",
                callback=lambda: executou.__setitem__("post", True) or "PUBLICADO",
                ask_uid=ask_post_uid,
            )
            self.assertTrue(res_post_ok["executado"])
            self.assertFalse(res_post_ok["bloqueado"])
            self.assertTrue(executou["post"])
            self.assertEqual(res_post_ok["resultado"], "PUBLICADO")

            # 3. Rejeição mantém ação crítica bloqueada para sempre
            ask_crit = gov.solicitar_aprovacao(
                categoria="ACAO_CRITICA",
                titulo="Alterar configuração crítica",
                canal_id="studio",
            )
            gov.rejeitar_ask(ask_crit["ask_uid"], decidido_por="lucas734", observacao="Negado")
            res_rejeitado = gov.executar_com_governanca(
                categoria="ACAO_CRITICA",
                titulo="Alterar configuração crítica",
                callback=lambda: executou.__setitem__("critica", True),
                ask_uid=ask_crit["ask_uid"],
            )
            self.assertFalse(res_rejeitado["executado"])
            self.assertTrue(res_rejeitado["bloqueado"])
            self.assertEqual(res_rejeitado["status"], "REJEITADO")
            self.assertFalse(executou["critica"])

            # 4. Monitoramento de orçamento cria ASK CUSTO_FINANCEIRO ao atingir limite
            alerta_orcamento = gov.verificar_orcamento_api(custo_adicional_usd=30.0)
            self.assertIsNotNone(alerta_orcamento)
            assert alerta_orcamento is not None
            self.assertEqual(alerta_orcamento["categoria"], "CUSTO_FINANCEIRO")
            self.assertEqual(alerta_orcamento["status"], "PENDENTE")

            # Deduplicação não cria ASK repetido
            alerta_dup = gov.verificar_orcamento_api(custo_adicional_usd=30.0)
            assert alerta_dup is not None
            self.assertEqual(alerta_dup["ask_uid"], alerta_orcamento["ask_uid"])

    def test_heartbeat_ciclo_completo_cria_asks_e_grava_logs(self) -> None:
        from src.orchestrator.approvals import ApprovalManager
        from src.orchestrator.heartbeat import HeartbeatConfig, HeartbeatOrchestrator
        from src.storage.logger_db import StudioLoggerDB

        with tempfile.TemporaryDirectory(prefix="gms_hb_test_") as tmp:
            tmp_path = Path(tmp)
            db = StudioLoggerDB(
                db_path=tmp_path / "logs.db",
                excel_path=tmp_path / "logs.xlsx",
                auto_export=True,
            )
            gov = ApprovalManager(db=db)

            # Simula entrega gerada pelo editor para o ciclo de heartbeat criar ASK de publicação
            def _mock_edit() -> Dict[str, Any]:
                db.registrar_corte_gerado(
                    {
                        "clip_id": "clip_hb_001",
                        "canal_id": "rei_do_aram",
                        "plataforma": "youtube_shorts",
                        "formato": "9:16",
                        "tipo_video": "individual",
                        "arquivo_video": str(tmp_path / "rei_do_aram_short.mp4"),
                        "arquivo_thumb": str(tmp_path / "rei_do_aram_short_thumb.png"),
                        "arquivo_metadata": str(tmp_path / "rei_do_aram_short.json"),
                        "titulo": "Zoeira no ARAM",
                        "duracao_seg": 22.0,
                        "status": "PRONTO",
                    }
                )
                return {"cortes_criados": 1, "erros": []}

            cfg = HeartbeatConfig(
                intervalo_segundos=1.0,
                habilitar_notificacao_macos=False,
            )
            hb = HeartbeatOrchestrator(
                db=db,
                approval_manager=gov,
                config=cfg,
                sync_fn=lambda: {"novos_clipes": [{"arquivo_caminho": "fake.mp4"}], "erros": []},
                analyze_fn=lambda clipes: {"aprovados": 1, "analisados": len(clipes), "erros": []},
                edit_fn=_mock_edit,
                thumb_fn=lambda: {"erros": []},
            )

            resultado = hb.executar_ciclo()
            self.assertEqual(resultado["status"], "OK")
            self.assertEqual(resultado["novos_clipes"], 1)
            self.assertEqual(resultado["aprovados"], 1)
            self.assertEqual(resultado["cortes_criados"], 1)
            self.assertGreaterEqual(resultado["asks_pendentes"], 1)

            # Verifica persistência do pulso e do ASK no SQLite + Excel
            self.assertEqual(len(db.listar_heartbeats(limit=10)), 1)
            asks_pendentes = gov.listar_pendentes(categoria="POST_PUBLICACAO")
            self.assertEqual(len(asks_pendentes), 1)
            self.assertEqual(asks_pendentes[0]["canal_id"], "rei_do_aram")
            self.assertTrue((tmp_path / "logs.xlsx").exists())

            # Regressão #38: erros na análise devem propagar e marcar status ALERTA
            hb_erro = HeartbeatOrchestrator(
                db=db,
                approval_manager=gov,
                config=cfg,
                sync_fn=lambda: {"novos_clipes": [{"arquivo_caminho": "fake.mp4"}], "erros": []},
                analyze_fn=lambda clipes: {
                    "aprovados": 0,
                    "analisados": len(clipes),
                    "erros": ["404 NOT_FOUND simulado"],
                },
                edit_fn=lambda: {"cortes_criados": 0, "erros": []},
                thumb_fn=lambda: {"erros": []},
            )
            res_erro = hb_erro.executar_ciclo()
            self.assertEqual(res_erro["status"], "ALERTA")
            self.assertTrue(any("404 NOT_FOUND" in e for e in res_erro.get("erros", [])))


class TestImportacaoSintaxeECLI(unittest.TestCase):
    """Garante zero erros de sintaxe/importação em todos os módulos e valida `run_studio.py`."""

    def test_compilacao_todos_arquivos_python(self) -> None:
        arquivos = list((PROJECT_ROOT / "src").rglob("*.py")) + [PROJECT_ROOT / "run_studio.py"]
        self.assertGreater(len(arquivos), 5)
        for arq in arquivos:
            py_compile.compile(str(arq), doraise=True)

    def test_importacao_todos_modulos_producao(self) -> None:
        modulos = [
            "src.storage.logger_db",
            "src.ingestion.drive_sync",
            "src.analysis.clip_analyzer",
            "src.thumbnails.thumb_generator",
            "src.editing.video_editor",
            "src.orchestrator.approvals",
            "src.orchestrator.heartbeat",
            "src.approval_ui.app",
            "run_studio",
        ]
        # Inclui módulos Agno e Habblaud se já criados
        if (PROJECT_ROOT / "src" / "agents" / "tools.py").exists():
            modulos.append("src.agents.tools")
        if (PROJECT_ROOT / "src" / "agents" / "studio_team.py").exists():
            modulos.append("src.agents.studio_team")
        if (PROJECT_ROOT / "src" / "habblaud_office" / "server.py").exists():
            modulos.append("src.habblaud_office")
            modulos.append("src.habblaud_office.server")

        for mod_nome in modulos:
            mod = importlib.import_module(mod_nome)
            self.assertIsNotNone(mod)

    def test_cli_run_studio_comandos_basicos(self) -> None:
        import run_studio

        with tempfile.TemporaryDirectory(prefix="gms_cli_test_") as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "cli_logs.db"
            excel_path = tmp_path / "cli_logs.xlsx"

            rc_export = run_studio.main(
                ["--export-logs", "--db-path", str(db_path), "--excel-path", str(excel_path)]
            )
            self.assertEqual(rc_export, 0)
            self.assertTrue(excel_path.exists())

            rc_asks = run_studio.main(
                ["--list-asks", "--db-path", str(db_path), "--excel-path", str(excel_path)]
            )
            self.assertEqual(rc_asks, 0)

            rc_agno = run_studio.main(
                [
                    "--agno",
                    "--agno-describe",
                    "--db-path",
                    str(db_path),
                    "--excel-path",
                    str(excel_path),
                ]
            )
            self.assertEqual(rc_agno, 0)

            # Verifica novas flags --all, --max-downloads, --no-browser e --habblaud no parser
            parser = run_studio.construir_parser()
            parsed = parser.parse_args(["--all", "--max-downloads", "0", "--no-browser"])
            self.assertTrue(parsed.all)
            self.assertEqual(parsed.max_downloads, 0)
            self.assertTrue(parsed.no_browser)

            parsed_hab = parser.parse_args(
                ["--habblaud", "--habblaud-host", "127.0.0.1", "--habblaud-port", "4747"]
            )
            self.assertTrue(parsed_hab.habblaud)
            self.assertEqual(parsed_hab.habblaud_host, "127.0.0.1")
            self.assertEqual(parsed_hab.habblaud_port, 4747)


class TestAgnoMultiagente(unittest.TestCase):
    """Valida o módulo multiagente Agno (`src/agents/studio_team.py` e `tools.py`)."""

    def test_describe_team_e_tools_com_contexto_isolado(self) -> None:
        from src.agents.studio_team import (
            AGNO_AVAILABLE,
            AGNO_IMPORT_ERROR,
            AGNO_PACKAGE_INSTALLED,
            AgnoNotInstalledError,
            create_studio_team,
            describe_team,
            format_team_overview,
        )
        from src.agents.tools import (
            StudioToolContext,
            configurar_contexto_tools,
            consultar_identidade_canal,
            consultar_regras_governanca_e_orcamento,
            listar_asks_pendentes,
            registrar_ask_aprovacao,
        )
        from src.storage.logger_db import StudioLoggerDB

        self.assertIsInstance(AGNO_PACKAGE_INSTALLED, bool)
        self.assertIsInstance(AGNO_IMPORT_ERROR, str)

        info = describe_team()
        self.assertEqual(info["team_id"], "studio_team")
        self.assertEqual(info.get("model") or info.get("model_id"), "gemini-3.5-flash-lite")
        membros_ids = {m["id"] for m in info["members"]}
        self.assertEqual(
            membros_ids,
            {"triador", "diretor_edicao", "brand_copy", "gatekeeper"},
        )
        overview = format_team_overview()
        self.assertIn("triador", overview)
        self.assertIn("gatekeeper", overview)

        if AGNO_AVAILABLE:
            team = create_studio_team(api_key="test_dummy_key_only")
            self.assertIsNotNone(team)
        else:
            with self.assertRaises(AgnoNotInstalledError):
                create_studio_team()

        with tempfile.TemporaryDirectory(prefix="gms_agno_test_") as tmp:
            tmp_path = Path(tmp)
            db = StudioLoggerDB(
                db_path=tmp_path / "agno_logs.db",
                excel_path=tmp_path / "agno_logs.xlsx",
                auto_export=True,
            )
            configurar_contexto_tools(
                StudioToolContext(
                    logger_db=db,
                    raw_clips_dir=tmp_path / "raw_clips",
                    output_dir=tmp_path / "output",
                )
            )
            try:
                identidade = json.loads(consultar_identidade_canal("leao_do_frenetico"))
                self.assertTrue(identidade["ok"])
                self.assertEqual(identidade["canal_id"], "leao_do_frenetico")
                self.assertEqual(identidade["identidade"]["game"], "valorant")

                gov_info = json.loads(consultar_regras_governanca_e_orcamento())
                self.assertTrue(gov_info["ok"])
                self.assertGreater(gov_info["governanca"]["monthly_api_budget_usd"], 0)
                self.assertIn("custo_acumulado_usd", gov_info["orcamento_status"])

                ask_res = json.loads(
                    registrar_ask_aprovacao(
                        categoria="POST_PUBLICACAO",
                        titulo="ASK criado via tool Agno",
                        descricao="Validação E2E",
                        canal_id="rei_do_aram",
                        plataforma="tiktok",
                    )
                )
                self.assertTrue(ask_res["ok"])
                self.assertEqual(ask_res["status"], "PENDENTE")

                pendentes = json.loads(listar_asks_pendentes())
                self.assertTrue(pendentes["ok"])
                self.assertEqual(pendentes["total_pendentes"], 1)
            finally:
                configurar_contexto_tools(None)


class TestHabblaudOffice(unittest.TestCase):
    """Valida o Escritório Virtual Pixel-Art Habblaud (`src/habblaud_office/server.py`)."""

    def test_servidor_http_api_state_demo_approve_e_reject(self) -> None:
        import socket
        import urllib.request

        from src.habblaud_office import start_habblaud_server
        from src.storage.logger_db import StudioLoggerDB

        # Encontra porta livre local efêmera
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            porta_livre = s.getsockname()[1]

        with tempfile.TemporaryDirectory(prefix="gms_habblaud_test_") as tmp:
            tmp_path = Path(tmp)
            db = StudioLoggerDB(
                db_path=tmp_path / "hab_logs.db",
                excel_path=tmp_path / "hab_logs.xlsx",
                auto_export=True,
            )
            srv = start_habblaud_server(
                host="127.0.0.1",
                port=porta_livre,
                logger_db=db,
                background=True,
            )
            try:
                base_url = srv.url

                # 1. GET / -> HTML pixel-art com canvas
                with urllib.request.urlopen(f"{base_url}/", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    html = resp.read().decode("utf-8")
                    self.assertIn("<canvas", html.lower())

                # 2. GET /api/health
                with urllib.request.urlopen(f"{base_url}/api/health", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    health = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(health.get("ok"))

                # 3. GET /api/state inicial
                with urllib.request.urlopen(f"{base_url}/api/state", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    state = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(len(state.get("agents", [])), 5)

                # 4. POST /api/asks/demo -> cria ASK pendente piscando
                req_demo = urllib.request.Request(
                    f"{base_url}/api/asks/demo",
                    data=json.dumps({"categoria": "POST_PUBLICACAO"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_demo, timeout=5) as resp:
                    self.assertIn(resp.status, (200, 201))
                    demo_res = json.loads(resp.read().decode("utf-8"))
                    ask_uid_1 = demo_res["ask"]["ask_uid"]
                    self.assertEqual(demo_res["ask"]["status"], "PENDENTE")

                # 5. POST /api/asks/<uid>/approve -> aprova no SQLite + Excel
                req_approve = urllib.request.Request(
                    f"{base_url}/api/asks/{ask_uid_1}/approve",
                    data=json.dumps({"observacao": "Aprovado no E2E"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_approve, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    app_res = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(app_res["ask"]["status"], "APROVADO")

                # 6. POST /api/asks/demo (financeiro) + reject -> rejeita no SQLite
                req_demo_fin = urllib.request.Request(
                    f"{base_url}/api/asks/demo",
                    data=json.dumps({"categoria": "CUSTO_FINANCEIRO"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_demo_fin, timeout=5) as resp:
                    demo_fin = json.loads(resp.read().decode("utf-8"))
                    ask_uid_2 = demo_fin["ask"]["ask_uid"]

                req_reject = urllib.request.Request(
                    f"{base_url}/api/asks/{ask_uid_2}/reject",
                    data=json.dumps({"observacao": "Rejeitado no E2E"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_reject, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    rej_res = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(rej_res["ask"]["status"], "REJEITADO")

                # 7. Segurança de mídia: path traversal (.env / /etc/passwd) DEVE retornar 403
                import urllib.error
                import urllib.parse

                for proibido in (".env", "../../../../etc/passwd"):
                    url_sec = f"{base_url}/api/media/video?path={urllib.parse.quote(proibido)}"
                    with self.assertRaises(urllib.error.HTTPError) as ctx_err:
                        urllib.request.urlopen(url_sec, timeout=5)
                    self.assertEqual(ctx_err.exception.code, 403)

                # 8. Streaming HTTP Range (206 Partial Content) se houver clipe real em data/raw_clips/
                raw_clips = sorted((PROJECT_ROOT / "data" / "raw_clips").glob("*.mp4"))
                if raw_clips:
                    rel_vid = str(raw_clips[0].relative_to(PROJECT_ROOT))
                    url_vid = f"{base_url}/api/media/video?path={urllib.parse.quote(rel_vid)}"
                    req_range = urllib.request.Request(
                        url_vid,
                        headers={"Range": "bytes=0-1023"},
                    )
                    with urllib.request.urlopen(req_range, timeout=5) as resp:
                        self.assertEqual(resp.status, 206)
                        self.assertEqual(resp.headers.get("Accept-Ranges"), "bytes")
                        self.assertEqual(len(resp.read()), 1024)

                self.assertTrue((tmp_path / "hab_logs.xlsx").exists())
            finally:
                srv.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
