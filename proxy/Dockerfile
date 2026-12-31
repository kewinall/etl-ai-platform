FROM python:3.12-alpine@sha256:5789aa194f757888f41fa3d48e14b6feaa1b57c0af0b56fcb1372d6474d3bff0
RUN apk upgrade --no-cache

RUN apk add --no-cache 'squid=7.6-r0' \
    && addgroup -S -g 10001 model-proxy \
    && adduser -S -D -H -u 10001 -G model-proxy model-proxy \
    && mkdir -p /var/cache/squid /var/log/squid /run/squid \
    && chown -R 10001:10001 /var/cache/squid /var/log/squid /run/squid

COPY squid.conf /etc/squid/squid.conf
USER 10001:10001
CMD ["squid", "-N", "-f", "/etc/squid/squid.conf"]
