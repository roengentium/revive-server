FROM alpine:3.20
RUN apk add --no-cache dnsmasq
COPY dnsmasq.conf.template /etc/dnsmasq.template
CMD ["sh", "-c", "sed s/__LAN_IP__/$LAN_IP/g /etc/dnsmasq.template > /etc/dnsmasq.conf && exec dnsmasq -k --log-queries --log-facility=-"]
