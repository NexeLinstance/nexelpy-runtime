FROM node:22-bookworm-slim AS node

FROM python:3.12-slim-bookworm

ARG NEXELPY_VERSION=1.16.16

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    MAINAPP_ENV=production \
    PORT=80 \
    TLS_PORT=8443

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        libatomic1 \
        libstdc++6 \
        nginx \
        supervisor \
    && rm -rf /var/lib/apt/lists/*

COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -sf /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -sf /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

RUN pip install --no-cache-dir \
        "nexelpy==${NEXELPY_VERSION}" \
        "uvicorn[standard]"

RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin appuser \
    && mkdir -p /app /data /data/venv /data/certs \
        /var/lib/nginx/body /var/lib/nginx/proxy /var/lib/nginx/fastcgi \
        /var/lib/nginx/uwsgi /var/lib/nginx/scgi \
        /var/log/nginx /var/run/nginx \
    && chown -R appuser:appuser \
        /app /data /var/lib/nginx /var/log/nginx /var/run/nginx \
        /etc/nginx/conf.d

COPY nginx/nginx.conf /etc/nginx/nginx.conf
COPY runtime /opt/nexelpy-runtime
COPY VERSION /opt/nexelpy-runtime/VERSION
RUN chmod +x /opt/nexelpy-runtime/entrypoint.sh

WORKDIR /app
USER appuser

EXPOSE 80 8443

ENTRYPOINT ["/opt/nexelpy-runtime/entrypoint.sh"]
