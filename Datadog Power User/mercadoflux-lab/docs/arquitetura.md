# Arquitetura 2.0 — MercadoFlux Lab

## Fluxo de checkout

```mermaid
flowchart TD
    U[Cliente no navegador] -->|HTTPS local / Web UI| W[web · Python FastAPI]
    W -->|GET produtos| C[catalog · Go]
    W -->|POST checkout multi-item| O[orders · Node.js]
    O -->|reservar estoque por SKU| C
    C -->|SQL| P1[(PostgreSQL catalogdb)]
    C -->|cache| R[(Redis)]
    O -->|POST quotes / HTTP| S[shipping · .NET ASP.NET Core]
    S -->|Npgsql / SQL| P2[(PostgreSQL shippingdb)]
    O -->|POST charge / HTTP| J[payment · Java Spring Boot]
    J -->|SQL| P3[(PostgreSQL paymentsdb)]
    O -->|SQL| P4[(PostgreSQL ordersdb)]
    O -->|AMQP| Q[(RabbitMQ fulfillment)]
    Q --> K[worker · Python]
    K -->|POST shipments / HTTP| S
    K -->|atualizar pedido| P4
    Q -->|rejeição sem requeue| D[(fulfillment.dead DLQ)]
    W -->|GET status| O
```

## Bancos de dados

- `catalogdb`: produtos e reservas de estoque. Redis armazena uma cópia temporária da lista.
- `ordersdb`: pedido, itens, estado de pagamento/expedição, CEP fictício e rastreamento. Orquestração da compra.
- `paymentsdb`: cobranças fictícias e status, com chave de ordem única.
- `shippingdb`: cotações por CEP e etiquetas idempotentes (um envio por pedido).

Cada banco é uma base lógica no **mesmo servidor PostgreSQL** para caber em notebooks. Este é um trade-off intencional: a topologia é mais leve, mas não simula isolamento de recursos entre bancos físicos.

## Dependências e incidentes

| Operação | Serviço | Falha exercitável |
|---|---|---|
| Navegar no catálogo | web / catalog | 500, cache miss, Redis fora, SQL lento |
| Reservar estoque | catalog | lock/contensão, HTTP 503 |
| Persistir pedido | orders | saturação do pool de PostgreSQL |
| Cotar frete | shipping .NET | HTTP 503, HTTP 429, timeout, SQL lento |
| Autorizar pagamento | payment | 402 de negócio, 503, timeout |
| Publicar mensagem | orders/Rabbit | evento ausente |
| Expedir | worker/shipping | consumidor pausado, mensagem inválida, etiqueta 503/DLQ |

## Containerização

**Docker Compose:** `postgres` + `db-migrate` + `redis` + `rabbitmq` + `prometheus` + seis serviços de aplicação. `db-migrate` não é uma aplicação em execução contínua: é um job de migração SQL que deve sair com código 0. Sem bind mounts dependentes do caminho do host.

**Kubernetes:** Deployments/Services dos processos de longa duração e Job de migração. Um único Pod por serviço e dados PostgreSQL em `emptyDir`; infraestrutura pedagógica, não produção. Os manifests não instalam Datadog automaticamente.

