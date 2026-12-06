FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN groupadd --system --gid 10001 vertica-otel \
    && useradd --system --uid 10001 --gid vertica-otel --create-home vertica-otel

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY metadata ./metadata

RUN pip install --no-cache-dir '.[grpc]' \
    && rm -rf /root/.cache/pip

RUN mkdir -p /var/lib/vertica-otel \
    && chown -R vertica-otel:vertica-otel /var/lib/vertica-otel

COPY deploy/docker/config.example.yaml /etc/vertica-otel/config.example.yaml
COPY metadata /etc/vertica-otel/metadata

USER vertica-otel

EXPOSE 8080
VOLUME ["/var/lib/vertica-otel"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3)"

ENTRYPOINT ["vertica-otel"]
CMD ["run", "--config", "/etc/vertica-otel/config.yaml"]
