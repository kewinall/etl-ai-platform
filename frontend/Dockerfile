FROM node:22-bookworm-slim@sha256:d91226b0c15d3ca6b84170510bcde09f1d495a1b6a4dfbf82d6243a3a4ff6180 AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY index.html tsconfig.json vite.config.ts ./
COPY src ./src
RUN npm run check

FROM nginx:stable-alpine@sha256:47928bf67eb62a1863cb08d9ecb52d3e704304ba614eaee17884204677702951
RUN apk add --no-cache curl=8.23.0-r0 libcurl=8.23.0-r0 brotli-libs=1.2.1-r0
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
RUN nginx -t
EXPOSE 8080
