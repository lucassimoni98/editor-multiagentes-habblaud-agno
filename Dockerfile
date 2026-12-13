FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# FFmpeg completo (com codecs + libass/fontconfig) e fontes padrão para legendas/thumbnails
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    fonts-dejavu-core \
    fonts-liberation \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt
RUN pip install --upgrade pip && pip install -r /app/requirements.txt

# Copia apenas código, configuração e documentação (NUNCA copia .env)
COPY config /app/config
COPY docs /app/docs
COPY src /app/src
COPY run_studio.py /app/run_studio.py
COPY init_studio.sh /app/init_studio.sh

RUN mkdir -p /app/data/raw_clips /app/output

EXPOSE 4747 7777

CMD ["python", "run_studio.py", "--daemon", "--no-notify"]
