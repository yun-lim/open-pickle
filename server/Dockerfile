FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Playwright 드라이버(node)는 ARM64 에서 libatomic 이 필요하다.
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml ./
COPY app ./app
COPY db ./db

RUN pip install --upgrade pip && pip install ".[browser]"

# 외부 페이지를 여는 브라우저. api 와 같은 Playwright 버전을 쓰되 비밀은 넣지 않는다.
FROM base AS browser

ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    HOME=/tmp
# 한글 글꼴은 만든 PDF 에 쓴다.
RUN playwright install --with-deps --only-shell chromium \
    && apt-get update && apt-get install -y --no-install-recommends fonts-nanum \
    && rm -rf /var/lib/apt/lists/*
COPY browser-server.json ./
USER 65534:65534
EXPOSE 3000
CMD ["playwright", "launch-server", "--browser", "chromium", "--config", "browser-server.json"]

FROM base AS api

EXPOSE 8000

# 앱은 연결을 5분까지 다시 쓴다. 서버가 먼저 끊으면(기본 5초) 그 순간 보낸 메시지가 사라진다.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-keep-alive", "330"]
