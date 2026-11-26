FROM python:3.12-slim
# libcairo2: SVG 도면 미리보기(cairosvg)
RUN apt-get update && apt-get install -y --no-install-recommends libcairo2 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY . /app
RUN pip install --no-cache-dir -e '.[backend,postgres]' -r requirements-a-search.txt
ENV OPTIDOCU_REPOSITORY_ROOT=/app
ENV OPTIDOCU_STORAGE_ROOT=/var/lib/optidocu
EXPOSE 8000
CMD ["python", "-m", "optidocu.backend", "serve", "--host", "0.0.0.0"]
