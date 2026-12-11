FROM golang:1.24-alpine AS builder
WORKDIR /src
COPY go.mod main.go ./
RUN go mod tidy && CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /catalog .
FROM alpine:3.21
RUN adduser -D lab
USER lab
COPY --from=builder /catalog /catalog
EXPOSE 8001
CMD ["/catalog"]
