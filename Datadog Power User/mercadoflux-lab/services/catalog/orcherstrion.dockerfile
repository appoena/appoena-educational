FROM golang:1.26-alpine AS builder
WORKDIR /src
COPY go.mod main.go ./
RUN go install github.com/DataDog/orchestrion@v1.15.0
RUN orchestrion pin && go mod tidy
RUN CGO_ENABLED=0 orchestrion go build -trimpath -o /catalog .

FROM alpine:3.21
RUN adduser -D lab
USER lab
COPY --from=builder /catalog /catalog
EXPOSE 8001
CMD ["/catalog"]