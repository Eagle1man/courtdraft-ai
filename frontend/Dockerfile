# Frontend CourtDraft AI (статические HTML/JS/CSS)
# Контекст сборки: ./frontend (см. docker-compose.yml)

FROM nginx:1.27-alpine

# Конфиг с проксированием /api в backend-сервис compose.
COPY nginx.conf /etc/nginx/conf.d/default.conf

# Статические файлы интерфейса (без Dockerfile/nginx.conf в web-root).
COPY . /usr/share/nginx/html/
RUN rm -f /usr/share/nginx/html/Dockerfile /usr/share/nginx/html/nginx.conf

EXPOSE 80

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["wget", "--spider", "-q", "http://127.0.0.1/"]
