"""Pipeline de triagem rigorosa de clipes: pré-checagem FFprobe/FFmpeg + Gemini Multimodal.

Fluxo por clipe:
1. Pré-checagem técnica local (`ffprobe` + `ffmpeg -af volumedetect`):
   - Detecta arquivos corrompidos ou sem stream de vídeo.
   - Detecta clipes sem trilha de áudio ou com volume praticamente mudo
     (descarta imediatamente como `DESCARTADO_SEM_AUDIO` sem gastar API).
2. Análise multimodal via `google-genai` (vídeo + áudio):
   - Classifica em `APROVADO`, `DESCARTADO_SEM_AUDIO`, `DESCARTADO_ATRASADO`,
     `DESCARTADO_CHEAT_REVIEW` ou `DESCARTADO_SEM_QUERER`.
   - Identifica jogo (`valorant` -> `leao_do_frenetico`, `lol` -> `rei_do_aram`).
   - Extrai janela de corte, legendas estilizadas, momentos de zoom no chat,
     frame ideal para thumbnail e metadados de publicação.
3. Persiste o resultado no SQLite (`clipes_analisados`), exporta `data/studio_logs.xlsx`
   e atualiza o manifesto `data/triagem.json`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from src.ingestion.drive_sync import ClipArquivo, calcular_hash_arquivo
from src.storage.logger_db import StudioLoggerDB, agora_iso, resolver_raiz_projeto

try:
    from dotenv import load_dotenv

    load_dotenv(resolver_raiz_projeto() / ".env")
except ImportError:
    pass


STATUS_TRIAGEM_VALIDOS = {
    "APROVADO",
    "DESCARTADO_SEM_AUDIO",
    "DESCARTADO_ATRASADO",
    "DESCARTADO_CHEAT_REVIEW",
    "DESCARTADO_SEM_QUERER",
}

GAME_TO_CHANNEL_DEFAULT: Dict[str, str] = {
    "valorant": "leao_do_frenetico",
    "lol": "rei_do_aram",
}

PLAYER_NICKS_DEFAULT: List[str] = ["lucas734", "lucassimoni"]

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
FALLBACK_GEMINI_MODELS: Sequence[str] = (
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
)

PROMPT_SISTEMA_FALLBACK = (
    "Você é o Editor-Chefe e Diretor de Triagem da Gaming Media Studio, responsável "
    "pelos canais de humor/zoeira 'Leão do Frenético' (Valorant) e 'Rei do ARAM' (LoL). "
    "Os nicks do jogador são 'lucas734' e 'lucassimoni'. Responda SEMPRE em JSON válido."
)

PROMPT_USUARIO_FALLBACK = (
    "Analise vídeo, áudio e chat deste clipe do jogador {player_nicks}. "
    "Classifique em APROVADO, DESCARTADO_SEM_AUDIO, DESCARTADO_ATRASADO, "
    "DESCARTADO_CHEAT_REVIEW ou DESCARTADO_SEM_QUERER. Identifique game (valorant/lol/desconhecido), "
    "channel_id (leao_do_frenetico/rei_do_aram/null), humor_score (0-10), cut_start_sec, cut_end_sec, "
    "thumbnail_frame_sec, subtitles, chat_zoom_moments e copy (clip_slug, thumb_headline, hook, "
    "titles, post_caption, hashtags). Retorne apenas JSON."
)


@dataclass
class InspecaoTecnica:
    """Resultado da inspeção técnica local com ffprobe/ffmpeg."""

    valido: bool
    corrompido: bool = False
    duracao_seg: float = 0.0
    largura: int = 0
    altura: int = 0
    fps: float = 0.0
    tem_stream_audio: bool = False
    tem_audio_valido: bool = False
    audio_rms_db: Optional[float] = None
    audio_max_db: Optional[float] = None
    erro: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _parse_fps(rate_str: str) -> float:
    """Converte fração de FPS do ffprobe (ex: '60000/1001') para float."""
    if not rate_str or rate_str in ("0/0", "N/A"):
        return 0.0
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        try:
            den_f = float(den)
            return round(float(num) / den_f, 2) if den_f else 0.0
        except ValueError:
            return 0.0
    try:
        return round(float(rate_str), 2)
    except ValueError:
        return 0.0


def inferir_jogo_por_nome(nome_arquivo: str) -> str:
    """Heurística simples baseada no nome do arquivo para metadados auxiliares."""
    nome_lower = (nome_arquivo or "").lower()
    if "valorant" in nome_lower:
        return "valorant"
    if "league of legends" in nome_lower or "lol" in nome_lower or "aram" in nome_lower:
        return "lol"
    return "outro"


def inspecionar_video_local(
    caminho_video: Path,
    limiar_max_db: float = -50.0,
    limiar_mean_db: float = -60.0,
) -> InspecaoTecnica:
    """Executa `ffprobe` e `ffmpeg -af volumedetect` para validar integridade e áudio."""
    caminho = Path(caminho_video)
    if not caminho.exists() or caminho.stat().st_size == 0:
        return InspecaoTecnica(
            valido=False,
            corrompido=True,
            erro="Arquivo inexistente ou vazio.",
        )

    ffprobe_bin = shutil.which("ffprobe")
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffprobe_bin:
        return InspecaoTecnica(
            valido=False,
            corrompido=False,
            erro="Binário 'ffprobe' não encontrado no PATH.",
        )

    # 1. ffprobe para streams e duração
    try:
        proc = subprocess.run(
            [
                ffprobe_bin,
                "-v",
                "error",
                "-show_format",
                "-show_streams",
                "-of",
                "json",
                str(caminho),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0:
            return InspecaoTecnica(
                valido=False,
                corrompido=True,
                erro=f"ffprobe falhou: {(proc.stderr or '').strip()}",
            )
        meta = json.loads(proc.stdout or "{}")
    except Exception as exc:
        return InspecaoTecnica(
            valido=False,
            corrompido=True,
            erro=f"Exceção no ffprobe: {exc}",
        )

    streams = meta.get("streams", [])
    fmt = meta.get("format", {})
    video_streams = [s for s in streams if s.get("codec_type") == "video"]
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]

    if not video_streams:
        return InspecaoTecnica(
            valido=False,
            corrompido=True,
            erro="Arquivo não contém trilha de vídeo.",
        )

    v0 = video_streams[0]
    duracao_raw = fmt.get("duration") or v0.get("duration") or 0.0
    try:
        duracao_seg = round(float(duracao_raw), 2)
    except (TypeError, ValueError):
        duracao_seg = 0.0

    largura = int(v0.get("width") or 0)
    altura = int(v0.get("height") or 0)
    fps = _parse_fps(str(v0.get("avg_frame_rate") or v0.get("r_frame_rate") or "0"))

    if duracao_seg <= 0.1:
        return InspecaoTecnica(
            valido=False,
            corrompido=True,
            duracao_seg=duracao_seg,
            largura=largura,
            altura=altura,
            fps=fps,
            erro="Duração de vídeo inválida ou zerada.",
        )

    tem_stream_audio = len(audio_streams) > 0
    if not tem_stream_audio:
        return InspecaoTecnica(
            valido=True,
            corrompido=False,
            duracao_seg=duracao_seg,
            largura=largura,
            altura=altura,
            fps=fps,
            tem_stream_audio=False,
            tem_audio_valido=False,
            audio_rms_db=None,
            audio_max_db=None,
            erro="Clipe sem trilha de áudio.",
        )

    # 2. ffmpeg volumedetect para verificar silêncio total / áudio inaudível
    mean_db: Optional[float] = None
    max_db: Optional[float] = None
    tem_audio_valido = True

    if ffmpeg_bin:
        try:
            vol_proc = subprocess.run(
                [
                    ffmpeg_bin,
                    "-hide_banner",
                    "-nostats",
                    "-i",
                    str(caminho),
                    "-af",
                    "volumedetect",
                    "-vn",
                    "-sn",
                    "-dn",
                    "-f",
                    "null",
                    "-",
                ],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            saida = vol_proc.stderr or ""
            m_mean = re.search(r"mean_volume:\s*(-?\d+(?:\.\d+)?)\s*dB", saida)
            m_max = re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?)\s*dB", saida)
            if m_mean:
                mean_db = float(m_mean.group(1))
            if m_max:
                max_db = float(m_max.group(1))

            if (max_db is not None and max_db <= limiar_max_db) or (
                mean_db is not None and mean_db <= limiar_mean_db
            ):
                tem_audio_valido = False
        except Exception:
            # Se volumedetect falhar por timeout, segue para validação multimodal
            tem_audio_valido = True

    return InspecaoTecnica(
        valido=True,
        corrompido=False,
        duracao_seg=duracao_seg,
        largura=largura,
        altura=altura,
        fps=fps,
        tem_stream_audio=True,
        tem_audio_valido=tem_audio_valido,
        audio_rms_db=mean_db,
        audio_max_db=max_db,
        erro="" if tem_audio_valido else "Áudio muito baixo ou mudo detectado via FFmpeg.",
    )


def _limpar_e_carregar_json(texto: str) -> Dict[str, Any]:
    """Extrai e faz parse de um objeto JSON mesmo se vier envolvido em blocos markdown."""
    limpo = (texto or "").strip()
    if limpo.startswith("```"):
        limpo = re.sub(r"^```(?:json)?\s*", "", limpo, flags=re.IGNORECASE)
        limpo = re.sub(r"\s*```$", "", limpo)
    try:
        dados = json.loads(limpo)
        return dados if isinstance(dados, dict) else {}
    except json.JSONDecodeError:
        inicio = limpo.find("{")
        fim = limpo.rfind("}")
        if inicio != -1 and fim != -1 and fim > inicio:
            try:
                dados = json.loads(limpo[inicio : fim + 1])
                return dados if isinstance(dados, dict) else {}
            except json.JSONDecodeError:
                return {}
        return {}


class ClipAnalyzer:
    """Analisador multimodal de clipes com pré-checagem técnica + Gemini (`google-genai`)."""

    def __init__(
        self,
        logger_db: Optional[StudioLoggerDB] = None,
        triagem_path: Optional[Path] = None,
        prompts_path: Optional[Path] = None,
        channels_path: Optional[Path] = None,
        model_name: Optional[str] = None,
        api_key: Optional[str] = None,
    ) -> None:
        raiz = resolver_raiz_projeto()
        self.logger_db = logger_db or StudioLoggerDB()
        self.triagem_path = (
            Path(triagem_path) if triagem_path else raiz / "data" / "triagem.json"
        )
        self.prompts_path = (
            Path(prompts_path)
            if prompts_path
            else raiz / "config" / "agent_prompts.json"
        )
        self.channels_path = (
            Path(channels_path)
            if channels_path
            else raiz / "config" / "channels.json"
        )

        self.prompts_config = self._carregar_json_arquivo(self.prompts_path)
        self.channels_config = self._carregar_json_arquivo(self.channels_path)

        self.player_nicks: List[str] = list(
            self.channels_config.get("player_nicks") or PLAYER_NICKS_DEFAULT
        )
        self.game_to_channel: Dict[str, str] = dict(
            self.prompts_config.get("game_to_channel") or GAME_TO_CHANNEL_DEFAULT
        )
        self.model_name = (
            model_name
            or os.environ.get("GEMINI_MODEL")
            or self.prompts_config.get("default_model")
            or DEFAULT_GEMINI_MODEL
        )
        # Lista ordenada de modelos para fallback automático caso o modelo configurado retorne 404
        candidatos: List[str] = [self.model_name]
        fallback_cfg = str(self.prompts_config.get("fallback_model") or "").strip()
        if fallback_cfg and fallback_cfg not in candidatos:
            candidatos.append(fallback_cfg)
        for m in FALLBACK_GEMINI_MODELS:
            if m not in candidatos:
                candidatos.append(m)
        self.model_fallbacks: List[str] = candidatos
        self.api_key = (
            api_key
            if api_key is not None
            else os.environ.get("GEMINI_API_KEY", "").strip()
        )

    @staticmethod
    def _carregar_json_arquivo(caminho: Path) -> Dict[str, Any]:
        if not caminho.exists():
            return {}
        try:
            with open(caminho, "r", encoding="utf-8") as f:
                dados = json.load(f)
            return dados if isinstance(dados, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _obter_prompt_triagem(self) -> tuple[str, str]:
        prompt_cfg = (self.prompts_config.get("prompts") or {}).get(
            "clip_triage_and_script", {}
        )
        sistema = str(prompt_cfg.get("system_instruction") or PROMPT_SISTEMA_FALLBACK)
        template = str(prompt_cfg.get("user_prompt_template") or PROMPT_USUARIO_FALLBACK)
        nicks_str = ", ".join(self.player_nicks)
        usuario = template.replace("{player_nicks}", nicks_str)
        return sistema, usuario

    def _chamar_gemini_multimodal(
        self, caminho_video: Path
    ) -> tuple[Dict[str, Any], float]:
        """Faz upload do vídeo para a Gemini Files API, solicita triagem JSON e limpa o upload."""
        if not self.api_key:
            raise RuntimeError(
                "GEMINI_API_KEY não configurada. Defina GEMINI_API_KEY no arquivo .env."
            )

        try:
            from google import genai  # type: ignore
            from google.genai import types  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "Biblioteca 'google-genai' não instalada. Execute: pip install -r requirements.txt"
            ) from exc

        client = genai.Client(api_key=self.api_key)
        sistema, usuario = self._obter_prompt_triagem()

        uploaded_file = None
        try:
            uploaded_file = client.files.upload(file=str(caminho_video))

            # Aguarda o processamento do vídeo na Gemini Files API
            inicio_espera = time.time()
            while getattr(uploaded_file, "state", None) and str(
                uploaded_file.state
            ).upper().endswith("PROCESSING"):
                if time.time() - inicio_espera > 180:
                    raise TimeoutError(
                        f"Timeout aguardando processamento do vídeo {caminho_video.name} no Gemini."
                    )
                time.sleep(2)
                uploaded_file = client.files.get(name=uploaded_file.name)

            if getattr(uploaded_file, "state", None) and "FAILED" in str(
                uploaded_file.state
            ).upper():
                raise RuntimeError(
                    f"Gemini falhou ao processar o arquivo de vídeo: {caminho_video.name}"
                )

            response = None
            ultimo_erro: Optional[Exception] = None
            modelos_tentar: List[str] = list(self.model_fallbacks)
            idx = 0
            while idx < len(modelos_tentar):
                modelo_atual = modelos_tentar[idx]
                idx += 1
                try:
                    response = client.models.generate_content(
                        model=modelo_atual,
                        contents=[uploaded_file, usuario],
                        config=types.GenerateContentConfig(
                            system_instruction=sistema,
                            response_mime_type="application/json",
                            temperature=0.2,
                        ),
                    )
                    self.model_name = modelo_atual
                    break
                except Exception as exc:
                    ultimo_erro = exc
                    msg_erro = str(exc)
                    if "404" in msg_erro or "NOT_FOUND" in msg_erro:
                        # Se a própria API sugerir um modelo substituto (ex: models/gemini-3.5-flash-lite), prioriza-o
                        sugerido = re.search(
                            r"use\s+models/([a-zA-Z0-9._-]+)", msg_erro
                        )
                        if sugerido:
                            nome_sugerido = sugerido.group(1)
                            if nome_sugerido not in modelos_tentar:
                                modelos_tentar.insert(idx, nome_sugerido)
                        continue
                    raise

            if response is None:
                raise RuntimeError(
                    f"Nenhum modelo Gemini disponível ({', '.join(modelos_tentar)}): {ultimo_erro}"
                )

            dados = _limpar_e_carregar_json(getattr(response, "text", "") or "")
            custo_usd = self._estimar_custo_resposta(response)
            return dados, custo_usd
        finally:
            if uploaded_file is not None and getattr(uploaded_file, "name", None):
                try:
                    client.files.delete(name=uploaded_file.name)
                except Exception:
                    pass

    @staticmethod
    def _estimar_custo_resposta(response: Any) -> float:
        """Estima custo em USD usando `usage_metadata` (tarifa base Gemini 2.5 Flash)."""
        usage = getattr(response, "usage_metadata", None)
        if not usage:
            return 0.002
        input_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
        output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)
        # Estimativa conservadora: $0.15 / 1M input, $0.60 / 1M output
        custo = (input_tokens * 0.15 + output_tokens * 0.60) / 1_000_000.0
        return round(max(custo, 0.0005), 6)

    def _normalizar_resultado_manifesto(
        self,
        clip_arquivo: ClipArquivo,
        inspecao: InspecaoTecnica,
        bruto_ia: Dict[str, Any],
        custo_usd: float,
    ) -> Dict[str, Any]:
        """Normaliza a resposta do Gemini (schema do architect) para `data/triagem.json`."""
        status_ia = str(
            bruto_ia.get("status")
            or bruto_ia.get("status_triagem")
            or "DESCARTADO_SEM_QUERER"
        ).upper()
        if status_ia not in STATUS_TRIAGEM_VALIDOS:
            status_ia = "DESCARTADO_SEM_QUERER"

        jogo = str(
            bruto_ia.get("game")
            or bruto_ia.get("jogo")
            or inferir_jogo_por_nome(clip_arquivo.arquivo_nome)
        ).lower()
        if jogo not in ("valorant", "lol"):
            jogo = "outro"

        canal_id = str(
            bruto_ia.get("channel_id")
            or bruto_ia.get("canal_id")
            or self.game_to_channel.get(jogo, "")
            or ""
        )
        if jogo == "outro":
            canal_id = ""

        # humor_score (0..10 no prompt do architect) -> score_zoeira (0..100)
        humor_raw = bruto_ia.get("humor_score")
        if humor_raw is not None:
            try:
                humor_val = float(humor_raw)
                score_zoeira = (
                    int(round(humor_val * 10)) if humor_val <= 10 else int(round(humor_val))
                )
            except (TypeError, ValueError):
                score_zoeira = 0
        else:
            score_zoeira = int(bruto_ia.get("score_zoeira") or 0)
        score_zoeira = max(0, min(100, score_zoeira))

        # Timestamps de corte seguros dentro da duração do clipe
        inicio_corte = float(bruto_ia.get("cut_start_sec") or 0.0)
        fim_corte = float(bruto_ia.get("cut_end_sec") or inspecao.duracao_seg)
        if inspecao.duracao_seg > 0:
            inicio_corte = max(0.0, min(inicio_corte, inspecao.duracao_seg))
            fim_corte = max(inicio_corte, min(fim_corte, inspecao.duracao_seg))
            if fim_corte - inicio_corte < 1.0:
                inicio_corte = 0.0
                fim_corte = inspecao.duracao_seg

        # Legendas normalizadas
        legendas: List[Dict[str, Any]] = []
        for sub in bruto_ia.get("subtitles") or []:
            if not isinstance(sub, dict):
                continue
            estilo = str(sub.get("style") or "normal")
            legendas.append(
                {
                    "inicio_seg": float(sub.get("start_sec", sub.get("inicio_seg", 0.0))),
                    "fim_seg": float(sub.get("end_sec", sub.get("fim_seg", 0.0))),
                    "texto": str(sub.get("text", sub.get("texto", ""))).strip(),
                    "destaque": estilo in ("zoeira", "grito", "chat")
                    or bool(sub.get("destaque", False)),
                    "falante": str(sub.get("speaker", sub.get("falante", ""))),
                    "estilo": estilo,
                    "highlight_words": list(sub.get("highlight_words") or []),
                }
            )

        # Zooms de chat normalizados
        zooms_chat: List[Dict[str, Any]] = []
        for zoom in bruto_ia.get("chat_zoom_moments") or []:
            if not isinstance(zoom, dict):
                continue
            zooms_chat.append(
                {
                    "inicio_seg": float(zoom.get("start_sec", zoom.get("inicio_seg", 0.0))),
                    "fim_seg": float(zoom.get("end_sec", zoom.get("fim_seg", 0.0))),
                    "regiao": str(zoom.get("regiao") or "bottom_left"),
                    "motivo": str(zoom.get("reason", zoom.get("motivo", ""))),
                    "texto_chat": str(zoom.get("chat_text", zoom.get("texto_chat", ""))),
                }
            )

        # Thumbnail e Copy
        copy_ia = bruto_ia.get("copy") if isinstance(bruto_ia.get("copy"), dict) else {}
        titles_ia = (
            copy_ia.get("titles") if isinstance(copy_ia.get("titles"), dict) else {}
        )
        thumb_ts = float(
            bruto_ia.get("thumbnail_frame_sec")
            or round((inicio_corte + fim_corte) / 2.0, 2)
        )
        if inspecao.duracao_seg > 0:
            thumb_ts = max(0.0, min(thumb_ts, inspecao.duracao_seg))

        titulo_yt = str(
            titles_ia.get("youtube_horizontal")
            or copy_ia.get("thumb_headline")
            or Path(clip_arquivo.arquivo_nome).stem
        )
        titulo_curto = str(
            titles_ia.get("youtube_shorts")
            or titles_ia.get("tiktok")
            or copy_ia.get("thumb_headline")
            or titulo_yt
        )

        clip_id = f"clip_{clip_arquivo.file_hash[:12]}"
        motivo = "" if status_ia == "APROVADO" else str(bruto_ia.get("reason") or "")

        return {
            "clip_id": clip_id,
            "file_hash": clip_arquivo.file_hash,
            "arquivo_nome": clip_arquivo.arquivo_nome,
            "arquivo_caminho": clip_arquivo.arquivo_caminho,
            "drive_file_id": clip_arquivo.drive_file_id,
            "duracao_seg": inspecao.duracao_seg,
            "audio_rms_db": inspecao.audio_rms_db,
            "tem_audio_valido": inspecao.tem_audio_valido,
            "status_triagem": status_ia,
            "motivo_descarte": motivo,
            "jogo": jogo,
            "canal_id": canal_id,
            "nicks_detectados": list(self.player_nicks),
            "score_zoeira": score_zoeira,
            "resumo_jogada": str(bruto_ia.get("reason") or ""),
            "corte": {
                "inicio_seg": round(inicio_corte, 2),
                "fim_seg": round(fim_corte, 2),
            },
            "legendas": legendas,
            "zooms_chat": zooms_chat,
            "thumbnail": {
                "timestamp_seg": round(thumb_ts, 2),
                "texto_principal": str(copy_ia.get("thumb_headline") or "").upper(),
                "subtexto": str(copy_ia.get("hook") or ""),
                "expressao_destaque": "zoeira",
            },
            "metadados_post": {
                "clip_slug": str(copy_ia.get("clip_slug") or clip_id),
                "titulo_youtube": titulo_yt,
                "titulo_curto": titulo_curto,
                "titles_by_platform": titles_ia,
                "legenda_post": str(copy_ia.get("post_caption") or ""),
                "hashtags": list(copy_ia.get("hashtags") or []),
            },
            "custo_estimado_usd": custo_usd,
            "analisado_em": agora_iso(),
        }

    def _construir_descarte_local(
        self,
        clip_arquivo: ClipArquivo,
        inspecao: InspecaoTecnica,
        status_triagem: str,
        motivo: str,
    ) -> Dict[str, Any]:
        """Monta registro padronizado para clipes descartados na pré-checagem técnica."""
        jogo = inferir_jogo_por_nome(clip_arquivo.arquivo_nome)
        canal_id = self.game_to_channel.get(jogo, "")
        clip_id = f"clip_{clip_arquivo.file_hash[:12]}"
        return {
            "clip_id": clip_id,
            "file_hash": clip_arquivo.file_hash,
            "arquivo_nome": clip_arquivo.arquivo_nome,
            "arquivo_caminho": clip_arquivo.arquivo_caminho,
            "drive_file_id": clip_arquivo.drive_file_id,
            "duracao_seg": inspecao.duracao_seg,
            "audio_rms_db": inspecao.audio_rms_db,
            "tem_audio_valido": inspecao.tem_audio_valido,
            "status_triagem": status_triagem,
            "motivo_descarte": motivo,
            "jogo": jogo,
            "canal_id": canal_id,
            "nicks_detectados": [],
            "score_zoeira": 0,
            "resumo_jogada": motivo,
            "corte": {"inicio_seg": 0.0, "fim_seg": inspecao.duracao_seg},
            "legendas": [],
            "zooms_chat": [],
            "thumbnail": {
                "timestamp_seg": 0.0,
                "texto_principal": "",
                "subtexto": "",
                "expressao_destaque": "",
            },
            "metadados_post": {
                "clip_slug": clip_id,
                "titulo_youtube": "",
                "titulo_curto": "",
                "titles_by_platform": {},
                "legenda_post": "",
                "hashtags": [],
            },
            "custo_estimado_usd": 0.0,
            "analisado_em": agora_iso(),
        }

    def analisar_clipe(
        self,
        clip_ou_caminho: ClipArquivo | Path | str,
        usar_gemini: bool = True,
        salvar_no_db: bool = True,
    ) -> Dict[str, Any]:
        """Analisa um único clipe (pré-checagem local + Gemini multimodal se habilitado)."""
        if isinstance(clip_ou_caminho, ClipArquivo):
            clip = clip_ou_caminho
        else:
            caminho = Path(clip_ou_caminho).resolve()
            clip = ClipArquivo(
                arquivo_nome=caminho.name,
                arquivo_caminho=str(caminho),
                file_hash=calcular_hash_arquivo(caminho) if caminho.exists() else uuid.uuid4().hex,
                tamanho_bytes=caminho.stat().st_size if caminho.exists() else 0,
                drive_file_id="",
                origem="local",
            )

        inspecao = inspecionar_video_local(Path(clip.arquivo_caminho))

        if inspecao.corrompido or not inspecao.valido:
            resultado = self._construir_descarte_local(
                clip,
                inspecao,
                status_triagem="DESCARTADO_SEM_QUERER",
                motivo=f"Pré-checagem técnica reprovada: {inspecao.erro}",
            )
        elif not inspecao.tem_audio_valido:
            resultado = self._construir_descarte_local(
                clip,
                inspecao,
                status_triagem="DESCARTADO_SEM_AUDIO",
                motivo=inspecao.erro or "Áudio ausente ou abaixo do limiar mínimo.",
            )
        elif not usar_gemini:
            resultado = self._construir_descarte_local(
                clip,
                inspecao,
                status_triagem="DESCARTADO_SEM_QUERER",
                motivo="Análise Gemini desabilitada (somente pré-checagem técnica executada).",
            )
        else:
            bruto_ia, custo_usd = self._chamar_gemini_multimodal(Path(clip.arquivo_caminho))
            resultado = self._normalizar_resultado_manifesto(
                clip_arquivo=clip,
                inspecao=inspecao,
                bruto_ia=bruto_ia,
                custo_usd=custo_usd,
            )

        if salvar_no_db:
            self.logger_db.registrar_clipe_analisado(resultado, exportar=False)

        return resultado

    def analisar_lote(
        self,
        clipes: Sequence[ClipArquivo | Path | str],
        usar_gemini: bool = True,
    ) -> Dict[str, Any]:
        """Processa uma lista de clipes, persiste no SQLite, gera `data/triagem.json` e Excel."""
        exec_uid = self.logger_db.registrar_execucao(
            modulo="analysis.clip_analyzer",
            acao="triagem_lote_clipes",
            status="EM_ANDAMENTO",
            origem=f"{len(clipes)} clipes",
            destino=str(self.triagem_path),
            exportar=False,
        )

        resultados_lote: List[Dict[str, Any]] = []
        erros: List[str] = []

        for item in clipes:
            nome = item.arquivo_nome if isinstance(item, ClipArquivo) else Path(item).name
            try:
                res = self.analisar_clipe(item, usar_gemini=usar_gemini, salvar_no_db=True)
                resultados_lote.append(res)
            except Exception as exc:
                erros.append(f"{nome}: {exc}")

        manifesto = self.salvar_manifesto_triagem()
        manifesto["erros_ultimo_lote"] = list(erros)

        status_final = "CONCLUIDO" if not erros else "CONCLUIDO_COM_AVISOS"
        self.logger_db.finalizar_execucao(
            execucao_uid=exec_uid,
            status=status_final,
            detalhes={
                "processados_neste_lote": len(resultados_lote),
                "total_manifesto": manifesto["resumo"]["total"],
                "aprovados_manifesto": manifesto["resumo"]["aprovados"],
                "erros": erros,
            },
            erro="; ".join(erros[:3]),
            exportar=True,
        )
        return manifesto

    def salvar_manifesto_triagem(self) -> Dict[str, Any]:
        """Gera e grava `data/triagem.json` a partir dos clipes registrados no SQLite."""
        registros = self.logger_db.listar_clipes_analisados()
        clipes_manifesto: List[Dict[str, Any]] = []
        por_status: Dict[str, int] = {}
        por_canal: Dict[str, int] = {}

        for reg in registros:
            manifesto_item = reg.get("manifesto")
            if isinstance(manifesto_item, dict) and manifesto_item.get("clip_id"):
                item = manifesto_item
            else:
                item = {
                    "clip_id": reg["clip_id"],
                    "file_hash": reg["file_hash"],
                    "arquivo_nome": reg["arquivo_nome"],
                    "arquivo_caminho": reg["arquivo_caminho"],
                    "drive_file_id": reg["drive_file_id"],
                    "duracao_seg": reg["duracao_seg"],
                    "audio_rms_db": reg["audio_rms_db"],
                    "tem_audio_valido": reg["tem_audio_valido"],
                    "status_triagem": reg["status_triagem"],
                    "motivo_descarte": reg["motivo_descarte"],
                    "jogo": reg["jogo"],
                    "canal_id": reg["canal_id"],
                    "score_zoeira": reg["score_zoeira"],
                    "resumo_jogada": reg["resumo_jogada"],
                    "custo_estimado_usd": reg["custo_estimado_usd"],
                    "analisado_em": reg["analisado_em"],
                }
            clipes_manifesto.append(item)
            st = str(item.get("status_triagem") or "DESCONHECIDO")
            por_status[st] = por_status.get(st, 0) + 1
            cn = str(item.get("canal_id") or "")
            if cn:
                por_canal[cn] = por_canal.get(cn, 0) + 1

        aprovados = [c for c in clipes_manifesto if c.get("status_triagem") == "APROVADO"]
        descartados = [
            c for c in clipes_manifesto if c.get("status_triagem") != "APROVADO"
        ]

        manifesto = {
            "atualizado_em": agora_iso(),
            "resumo": {
                "total": len(clipes_manifesto),
                "aprovados": len(aprovados),
                "descartados": len(descartados),
                "por_status": por_status,
                "por_canal": por_canal,
            },
            "clipes": clipes_manifesto,
            "aprovados": aprovados,
            "descartados": descartados,
        }

        self.triagem_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.triagem_path, "w", encoding="utf-8") as f:
            json.dump(manifesto, f, ensure_ascii=False, indent=2)

        return manifesto
