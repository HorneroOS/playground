FROM alpine:3.20@sha256:d9e853e87e55526f6b2917df91a2115c36dd7c696a35be12163d44e6e2a4b6bc

RUN apk add --no-cache \
    bash \
    novnc \
    websockify

COPY start-wayvnc-bridge.sh /usr/local/bin/start-wayvnc-bridge.sh
RUN chmod 0755 /usr/local/bin/start-wayvnc-bridge.sh

USER 65532:65532
EXPOSE 6080

ENTRYPOINT ["/usr/local/bin/start-wayvnc-bridge.sh"]
