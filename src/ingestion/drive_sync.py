"""Sincronizador de clipes do Google Drive com fallback local e deduplicação via SQLite.

Ordem de prioridade para sincronização do Google Drive:
1. CLI oficial `gdrive` (`gdrive readonly ls --json` + `gdrive readonly download`).
2. Google Drive API v3 (quando `GOOGLE_API_KEY` estiver configurada).
3. `gdown` (para pastas públicas/compartilhadas).
4. Fallback automático para pasta local `data/raw_clips/`.

Clipes já processados (identificados por SHA-256 ou `drive_file_id` no SQLite)
são ignorados para evitar re-download e re-análise desnecessária.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from src.storage.logger_db import StudioLoggerDB, resolver_raiz_projeto

try:
    from dotenv import load_dotenv

    load_dotenv(resolver_raiz_projeto() / ".env")
except ImportError:
    pass


DEFAULT_DRIVE_FOLDER_ID = "1sOSeMCUvNx67Npfaz0O_wjlh_PABnpZG"
DEFAULT_DRIVE_FOLDER_URL = (
    f"https://drive.google.com/drive/folders/{DEFAULT_DRIVE_FOLDER_ID}"
)
EXTENSOES_VIDEO_SUPORTADAS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}


def extrair_folder_id(url_ou_id: str) -> str:
    """Extrai o ID da pasta a partir de uma URL do Google Drive ou retorna o próprio ID."""
    texto = (url_ou_id or "").strip()
    if not texto:
        return DEFAULT_DRIVE_FOLDER_ID
    match = re.search(r"/folders/([a-zA-Z0-9_-]+)", texto)
    if match:
        return match.group(1)
    return texto


def calcular_hash_arquivo(caminho: Path, tamanho_bloco: int = 1024 * 1024) -> str:
    """Calcula o hash SHA-256 de um arquivo local em streaming."""
    sha256 = hashlib.sha256()
    with open(caminho, "rb") as arquivo:
        while True:
            bloco = arquivo.read(tamanho_bloco)
            if not bloco:
                break
            sha256.update(bloco)
    return sha256.hexdigest()


@dataclass
class ClipArquivo:
    """Representa um arquivo de clipe pronto para entrar no pipeline de análise."""

    arquivo_nome: str
    arquivo_caminho: str
    file_hash: str
    tamanho_bytes: int
    drive_file_id: str = ""
    origem: str = "local"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SyncResult:
    """Resultado consolidado de uma execução de sincronização."""

    origem: str
    pasta_local: str
    drive_disponivel: bool = False
    total_remoto_videos: int = 0
    baixados_neste_ciclo: int = 0
    novos_clipes: List[ClipArquivo] = field(default_factory=list)
    ignorados_ja_processados: List[str] = field(default_factory=list)
    erros: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "origem": self.origem,
            "pasta_local": self.pasta_local,
            "drive_disponivel": self.drive_disponivel,
            "total_remoto_videos": self.total_remoto_videos,
            "baixados_neste_ciclo": self.baixados_neste_ciclo,
            "novos_clipes": [c.to_dict() for c in self.novos_clipes],
            "ignorados_ja_processados": list(self.ignorados_ja_processados),
            "erros": list(self.erros),
        }


class DriveSyncService:
    """Sincroniza clipes do Google Drive para `data/raw_clips/` com deduplicação."""

    def __init__(
        self,
        raw_clips_dir: Optional[Path] = None,
        folder_url_or_id: Optional[str] = None,
        logger_db: Optional[StudioLoggerDB] = None,
    ) -> None:
        raiz = resolver_raiz_projeto()
        self.raw_clips_dir = (
            Path(raw_clips_dir) if raw_clips_dir else raiz / "data" / "raw_clips"
        )
        self.raw_clips_dir.mkdir(parents=True, exist_ok=True)

        env_folder = (
            os.environ.get("GOOGLE_DRIVE_FOLDER_ID")
            or os.environ.get("DRIVE_FOLDER_URL")
            or os.environ.get("DRIVE_FOLDER_ID")
        )
        self.folder_id = extrair_folder_id(
            folder_url_or_id or env_folder or DEFAULT_DRIVE_FOLDER_ID
        )
        self.folder_url = (
            f"https://drive.google.com/drive/folders/{self.folder_id}"
        )
        self.logger_db = logger_db or StudioLoggerDB()
        self.index_path = self.raw_clips_dir.parent / "drive_sync_index.json"
        self.inventory_path = self.raw_clips_dir.parent / "drive_inventory.json"

    def _carregar_indice_drive(self) -> Dict[str, str]:
        """Carrega mapa `arquivo_nome -> drive_file_id` já baixados."""
        if not self.index_path.exists():
            return {}
        try:
            with open(self.index_path, "r", encoding="utf-8") as f:
                dados = json.load(f)
            return dados if isinstance(dados, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _salvar_indice_drive(self, indice: Dict[str, str]) -> None:
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.index_path, "w", encoding="utf-8") as f:
            json.dump(indice, f, ensure_ascii=False, indent=2)

    @staticmethod
    def gdrive_cli_disponivel() -> bool:
        """Verifica se a CLI oficial `gdrive` está disponível no PATH."""
        return shutil.which("gdrive") is not None

    def listar_arquivos_via_gdrive_cli(
        self, max_items: int = 0
    ) -> Tuple[bool, List[Dict[str, Any]], List[str]]:
        """Lista arquivos da pasta do Drive usando `gdrive readonly ls --json`."""
        if not self.gdrive_cli_disponivel():
            return False, [], ["CLI 'gdrive' não encontrada no PATH."]

        cmd = ["gdrive", "readonly", "ls", self.folder_id, "--max", str(max_items), "--json"]

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if proc.returncode != 0:
                msg = (proc.stderr or proc.stdout or "").strip()
                return False, [], [f"Falha em `gdrive readonly ls`: {msg}"]
            itens = json.loads(proc.stdout or "[]")
            if not isinstance(itens, list):
                return False, [], ["Saída inesperada da CLI `gdrive readonly ls`."]
            return True, itens, []
        except Exception as exc:
            return False, [], [f"Erro ao executar CLI `gdrive`: {exc}"]

    def _baixar_via_gdrive_cli(
        self,
        indice: Dict[str, str],
        max_downloads: Optional[int] = None,
    ) -> Tuple[bool, int, int, List[str]]:
        """Lista e baixa vídeos novos via CLI oficial `gdrive`."""
        ok, itens, erros = self.listar_arquivos_via_gdrive_cli(max_items=0)
        if not ok:
            return False, 0, 0, erros

        videos = [
            item
            for item in itens
            if Path(str(item.get("name") or "")).suffix.lower()
            in EXTENSOES_VIDEO_SUPORTADAS
        ]
        # Prioriza os mais recentes primeiro
        videos.sort(key=lambda x: str(x.get("modifiedTime") or ""), reverse=True)

        try:
            self.inventory_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.inventory_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "folder_id": self.folder_id,
                        "total_arquivos": len(itens),
                        "total_videos": len(videos),
                        "arquivos": itens,
                    },
                    f,
                    ensure_ascii=False,
                    indent=2,
                )
        except OSError:
            pass

        baixados = 0
        for item in videos:
            if max_downloads is not None and max_downloads > 0 and baixados >= max_downloads:
                break

            drive_id = str(item.get("id") or "")
            nome = str(item.get("name") or "")
            if not drive_id or not nome:
                continue

            if self.logger_db.clipe_ja_processado(drive_file_id=drive_id):
                continue

            destino = self.raw_clips_dir / nome
            if destino.exists() and destino.stat().st_size > 0:
                indice[nome] = drive_id
                continue

            temp_destino = self.raw_clips_dir / f".{nome}.downloading"
            try:
                proc = subprocess.run(
                    [
                        "gdrive",
                        "readonly",
                        "download",
                        drive_id,
                        "--out",
                        str(temp_destino),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=300,
                    check=False,
                )
                if proc.returncode != 0:
                    msg = (proc.stderr or proc.stdout or "").strip()
                    erros.append(f"Erro ao baixar '{nome}' ({drive_id}): {msg[:240]}")
                    if temp_destino.exists():
                        temp_destino.unlink()
                    if "RATE_LIMIT_EXCEEDED" in msg or "rateLimitExceeded" in msg:
                        erros.append(
                            "Rate limit do Google Drive atingido; interrompendo downloads restantes deste ciclo."
                        )
                        break
                    continue

                if temp_destino.exists() and temp_destino.stat().st_size > 0 and not destino.exists():
                    temp_destino.replace(destino)
                    indice[nome] = drive_id
                    baixados += 1
            except Exception as exc:
                erros.append(f"Exceção ao baixar '{nome}' ({drive_id}): {exc}")
                if temp_destino.exists():
                    temp_destino.unlink()

        self._salvar_indice_drive(indice)
        return True, len(videos), baixados, erros

    def _baixar_via_drive_api(
        self,
        api_key: str,
        indice: Dict[str, str],
        max_downloads: Optional[int] = None,
    ) -> Tuple[bool, int, int, List[str]]:
        """Lista e baixa vídeos novos via Google Drive API v3 usando API key pública."""
        erros: List[str] = []
        url_list = "https://www.googleapis.com/drive/v3/files"
        params = {
            "q": f"'{self.folder_id}' in parents and trashed = false",
            "fields": "files(id, name, mimeType, size, modifiedTime)",
            "pageSize": 100,
            "key": api_key,
        }
        try:
            resp = requests.get(url_list, params=params, timeout=15)
            resp.raise_for_status()
            arquivos = resp.json().get("files", [])
        except Exception as exc:
            erros.append(f"Falha ao listar Google Drive API: {exc}")
            return False, 0, 0, erros

        videos = [
            item
            for item in arquivos
            if Path(str(item.get("name") or "")).suffix.lower()
            in EXTENSOES_VIDEO_SUPORTADAS
        ]
        baixados = 0
        for item in videos:
            if max_downloads is not None and max_downloads > 0 and baixados >= max_downloads:
                break

            drive_id = str(item.get("id") or "")
            nome = str(item.get("name") or "")
            if self.logger_db.clipe_ja_processado(drive_file_id=drive_id):
                continue

            destino = self.raw_clips_dir / nome
            if destino.exists() and destino.stat().st_size > 0:
                indice[nome] = drive_id
                continue

            url_dl = f"https://www.googleapis.com/drive/v3/files/{drive_id}"
            try:
                with requests.get(
                    url_dl,
                    params={"alt": "media", "key": api_key},
                    stream=True,
                    timeout=120,
                ) as dl_resp:
                    dl_resp.raise_for_status()
                    with open(destino, "wb") as out:
                        for chunk in dl_resp.iter_content(chunk_size=1024 * 1024):
                            if chunk:
                                out.write(chunk)
                indice[nome] = drive_id
                baixados += 1
            except Exception as exc:
                erros.append(f"Erro ao baixar '{nome}' ({drive_id}): {exc}")

        self._salvar_indice_drive(indice)
        return True, len(videos), baixados, erros

    def _baixar_via_gdown(self) -> Tuple[bool, List[str]]:
        """Tenta baixar a pasta pública do Google Drive usando `gdown`."""
        try:
            import gdown  # type: ignore
        except ImportError:
            return False, [
                "Biblioteca 'gdown' não instalada. Use a CLI `gdrive`, instale `gdown` ou use a pasta local data/raw_clips/."
            ]

        try:
            gdown.download_folder(
                url=self.folder_url,
                output=str(self.raw_clips_dir),
                quiet=True,
                use_cookies=False,
                remaining_ok=True,
            )
            return True, []
        except Exception as exc:
            return False, [
                f"Falha ao baixar pasta do Google Drive via gdown ({self.folder_url}): {exc}"
            ]

    def _escanear_pasta_local(
        self,
        indice_drive: Dict[str, str],
        origem_padrao: str,
        incluir_ja_processados: bool = False,
    ) -> Tuple[List[ClipArquivo], List[str]]:
        """Varre `data/raw_clips/` e separa clipes inéditos dos já analisados."""
        novos: List[ClipArquivo] = []
        ignorados: List[str] = []

        arquivos = sorted(
            p
            for p in self.raw_clips_dir.rglob("*")
            if p.is_file() and p.suffix.lower() in EXTENSOES_VIDEO_SUPORTADAS
        )

        for caminho in arquivos:
            file_hash = calcular_hash_arquivo(caminho)
            drive_id = indice_drive.get(caminho.name, "")
            if not incluir_ja_processados and self.logger_db.clipe_ja_processado(
                file_hash=file_hash, drive_file_id=drive_id or None
            ):
                ignorados.append(str(caminho))
                continue

            novos.append(
                ClipArquivo(
                    arquivo_nome=caminho.name,
                    arquivo_caminho=str(caminho.resolve()),
                    file_hash=file_hash,
                    tamanho_bytes=caminho.stat().st_size,
                    drive_file_id=drive_id,
                    origem="google_drive" if drive_id else origem_padrao,
                )
            )

        return novos, ignorados

    def sincronizar(
        self,
        usar_drive: bool = True,
        incluir_ja_processados: bool = False,
        max_downloads: Optional[int] = None,
    ) -> SyncResult:
        """Executa a sincronização (CLI gdrive -> API -> gdown -> fallback local)."""
        if max_downloads is None:
            env_max = os.environ.get("DRIVE_MAX_DOWNLOADS_PER_SYNC", "").strip()
            if env_max.isdigit() and int(env_max) > 0:
                max_downloads = int(env_max)

        exec_uid = self.logger_db.registrar_execucao(
            modulo="ingestion.drive_sync",
            acao="sincronizar_clipes",
            status="EM_ANDAMENTO",
            origem=self.folder_url if usar_drive else str(self.raw_clips_dir),
            destino=str(self.raw_clips_dir),
            exportar=False,
        )

        indice_drive = self._carregar_indice_drive()
        erros: List[str] = []
        drive_ok = False
        total_remoto_videos = 0
        baixados_neste_ciclo = 0
        origem = "local_fallback"

        if usar_drive:
            # 1. Prioridade máxima: CLI oficial `gdrive`
            if self.gdrive_cli_disponivel():
                drive_ok, total_remoto_videos, baixados_neste_ciclo, cli_erros = (
                    self._baixar_via_gdrive_cli(
                        indice=indice_drive,
                        max_downloads=max_downloads,
                    )
                )
                erros.extend(cli_erros)
                if drive_ok:
                    origem = "google_drive_cli"

            # 2. Fallback: Google Drive API v3 (se API key disponível)
            if not drive_ok:
                api_key = os.environ.get("GOOGLE_API_KEY", "").strip()
                if api_key:
                    drive_ok, total_remoto_videos, baixados_neste_ciclo, api_erros = (
                        self._baixar_via_drive_api(
                            api_key=api_key,
                            indice=indice_drive,
                            max_downloads=max_downloads,
                        )
                    )
                    erros.extend(api_erros)
                    if drive_ok:
                        origem = "google_drive_api"

            # 3. Fallback: gdown
            if not drive_ok:
                drive_ok, gdown_erros = self._baixar_via_gdown()
                erros.extend(gdown_erros)
                if drive_ok:
                    origem = "google_drive_gdown"

        novos, ignorados = self._escanear_pasta_local(
            indice_drive=indice_drive,
            origem_padrao=origem,
            incluir_ja_processados=incluir_ja_processados,
        )

        resultado = SyncResult(
            origem=origem,
            pasta_local=str(self.raw_clips_dir.resolve()),
            drive_disponivel=drive_ok,
            total_remoto_videos=total_remoto_videos,
            baixados_neste_ciclo=baixados_neste_ciclo,
            novos_clipes=novos,
            ignorados_ja_processados=ignorados,
            erros=erros,
        )

        status_final = "CONCLUIDO" if not erros or novos else "CONCLUIDO_COM_AVISOS"
        self.logger_db.finalizar_execucao(
            execucao_uid=exec_uid,
            status=status_final,
            detalhes={
                "origem": origem,
                "drive_disponivel": drive_ok,
                "total_remoto_videos": total_remoto_videos,
                "baixados_neste_ciclo": baixados_neste_ciclo,
                "novos_clipes": len(novos),
                "ignorados_ja_processados": len(ignorados),
                "erros": erros[:5],
            },
            erro="; ".join(erros[:3]),
            exportar=True,
        )
        return resultado
