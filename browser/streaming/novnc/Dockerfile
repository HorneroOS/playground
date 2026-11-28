FROM alpine:3.20

RUN apk add --no-cache \
    bash \
    novnc \
    websockify

COPY start-wayvnc-bridge.sh /usr/local/bin/start-wayvnc-bridge.sh
RUN chmod 0755 /usr/local/bin/start-wayvnc-bridge.sh

USER 65532:65532
EXPOSE 6080

ENTRYPOINT ["/usr/local/bin/start-wayvnc-bridge.sh"]
