FROM node:22-alpine AS dependencies
WORKDIR /app
COPY web/package*.json ./
RUN npm ci
FROM dependencies AS build
COPY web/ ./
RUN npm run build
FROM nginxinc/nginx-unprivileged:1.28-alpine AS production
COPY web/nginx.conf /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html
ENV API_UPSTREAM=api:8000
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s CMD wget -q -O /dev/null http://127.0.0.1:8080/healthz || exit 1
