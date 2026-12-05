# Резервное копирование (P6): клиент PostgreSQL 16 и gpg.
FROM alpine:3.24
RUN apk upgrade --no-cache \
    && apk add --no-cache gnupg postgresql16-client tar
COPY scripts/backup.sh scripts/restore.sh /usr/local/bin/
RUN chmod 755 /usr/local/bin/backup.sh /usr/local/bin/restore.sh
ENTRYPOINT ["/usr/local/bin/backup.sh"]
