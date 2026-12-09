FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    STICKER_DATA_DIR=/data \
    SHELF_PORT=8767

WORKDIR /app
COPY . .

# Coolify 的容器健康检查依赖镜像里有 curl；顺便装 CA 证书。
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl ca-certificates \
 && rm -rf /var/lib/apt/lists/*

RUN useradd --user-group --create-home --uid 10001 shelf \
 && mkdir -p /data \
 && chown -R shelf:shelf /app /data

COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod +x /usr/local/bin/docker-entrypoint.sh

EXPOSE 8767
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["python3", "server.py"]
