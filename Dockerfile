FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir "Flask>=3.0" "PyYAML>=6.0" "waitress>=3.0"
ENV PYTHONUNBUFFERED=1
COPY services /srv
