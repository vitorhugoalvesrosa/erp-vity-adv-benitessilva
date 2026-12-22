"""Converte o áudio gravado no navegador em mensagem de voz do WhatsApp.

O navegador grava em WebM/Opus (Chrome, Edge), OGG/Opus (Firefox) ou MP4/AAC (Safari). Mensagem de
voz no WhatsApp precisa ser OGG com Opus, mono. A conversão usa o ffmpeg do servidor
(`apt install ffmpeg`).
"""

import os
import shutil
import subprocess
import tempfile

LIMITE_SEGUNDOS = 15 * 60  # uma mensagem de voz longa; acima disso, melhor mandar arquivo
TEMPO_MAXIMO_CONVERSAO = 120


class ErroAudio(Exception):
    """Mensagem segura para mostrar ao usuário."""


def converter_para_voz(conteudo):
    """Recebe os bytes gravados e devolve os bytes do OGG/Opus pronto para mensagem de voz."""
    if not conteudo:
        raise ErroAudio("A gravação veio vazia. Tente gravar de novo.")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise ErroAudio("O servidor ainda não tem o conversor de áudio (ffmpeg). Avise o administrador.")
    with tempfile.TemporaryDirectory(prefix="erp-audio-") as pasta:
        entrada = os.path.join(pasta, "gravacao")
        saida = os.path.join(pasta, "voz.ogg")
        with open(entrada, "wb") as arquivo:
            arquivo.write(conteudo)
        comando = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-i", entrada,
            "-vn", "-t", str(LIMITE_SEGUNDOS),
            "-ac", "1", "-ar", "48000",
            "-c:a", "libopus", "-b:a", "32k", "-application", "voip",
            "-avoid_negative_ts", "make_zero",
            "-f", "ogg", saida,
        ]
        try:
            resultado = subprocess.run(comando, capture_output=True, timeout=TEMPO_MAXIMO_CONVERSAO, check=False)
        except subprocess.TimeoutExpired as exc:
            raise ErroAudio("A conversão do áudio demorou demais. Tente uma gravação mais curta.") from exc
        if resultado.returncode != 0 or not os.path.exists(saida) or os.path.getsize(saida) == 0:
            raise ErroAudio("Não foi possível converter a gravação. Tente gravar de novo.")
        with open(saida, "rb") as arquivo:
            return arquivo.read()
