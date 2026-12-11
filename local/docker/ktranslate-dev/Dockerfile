# Patched ktranslate binary on the official runtime image (GeoIP, profiles, caps).
# Build context must be a ktranslate checkout (e.g. Mesverrum/ktranslate fix/otel-chf-flow-only).

FROM golang:1.25-alpine AS build
# The ktranslate branch's go.mod moves ahead of this base image (it asked for go >= 1.27.2 while
# the image shipped 1.25). Let go fetch the toolchain the module requires instead of failing.
ENV GOTOOLCHAIN=auto
RUN apk add --no-cache libpcap-dev gcc musl-dev bash
WORKDIR /src
COPY . .
RUN go generate ./pkg/version \
 && CGO_ENABLED=1 go build -tags dynamic -ldflags="-s -w" -o /ktranslate ./cmd/ktranslate

FROM quay.io/kentik/ktranslate:latest
USER root
COPY --from=build /ktranslate /usr/local/bin/ktranslate
RUN setcap cap_net_raw=+ep /usr/local/bin/ktranslate 2>/dev/null || true
USER ktranslate
