# 기본 이미지(마지막 단계)는 지금까지와 같은 백엔드다 — 운영 배포(deploy/aws)는 호스트에서 지은 화면을 붙여 쓴다.
# 화면까지 든 이미지는 `--target demo`(compose.demo.yaml · scripts/demo_up.sh)가 짓는다. 기본 빌드는 web 단계를 건너뛴다.
FROM node:22-slim AS web
WORKDIR /web
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci
COPY apps/web ./
RUN npm run build

FROM python:3.12-slim AS backend
# libcairo2: SVG 도면 미리보기(cairosvg)
RUN apt-get update && apt-get install -y --no-install-recommends libcairo2 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY . /app
RUN pip install --no-cache-dir -e '.[backend,postgres]' -r requirements-a-search.txt
ENV OPTIDOCU_REPOSITORY_ROOT=/app
ENV OPTIDOCU_STORAGE_ROOT=/var/lib/optidocu
EXPOSE 8000
CMD ["python", "-m", "optidocu.backend", "serve", "--host", "0.0.0.0"]

# 로컬 시연: API 가 화면(apps/web 빌드)을 같은 주소로 내준다(OPTIDOCU_WEB_DIST).
FROM backend AS demo
COPY --from=web /web/dist /opt/optidocu-web
ENV OPTIDOCU_WEB_DIST=/opt/optidocu-web

FROM backend
