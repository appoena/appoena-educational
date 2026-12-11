# MercadoFlux Lab

> **Aplicação fictícia, feita para instrumentar durante as aulas.** O projeto começa **SEM APM**: não instala nenhum tracer, não envia traces, não contém Collector ou OTLP e não implementa propagação automática de contexto. A instrumentação com SDKs **nativos do Datadog** será adicionada pelo instrutor/aluno. Logs JSON e métricas Prometheus já existem para investigação inicial. O SDK de RUM do navegador é opcional e desligado por padrão.

## Arquitetura e tecnologias

| Serviço | Linguagem/stack | Portas internas | Dependências |
|---|---|---:|---|
| `web` (BFF + interface) | Python 3.12 + FastAPI | 8000 | Catálogo, Orders, Shipping |
| `catalog` (preço e reserva) | Go | 8001 | PostgreSQL, Redis |
| `orders` (orquestrador) | Node.js + Express | 8002 | PostgreSQL, Catálogo, Shipping, Payment, RabbitMQ |
| `payment` (cobrança fictícia) | Java + Spring Boot | 8003 | PostgreSQL |
| **`shipping` (frete e etiquetas)** | **.NET 10 + ASP.NET Core + Npgsql** | **8006** | **PostgreSQL (`shippingdb`)** |
| `worker` (expedição assíncrona) | Python + Pika | 8005 / 9091 | RabbitMQ, PostgreSQL, Shipping |
| Dependências | PostgreSQL 16, Redis 7, RabbitMQ 3.13 | internas | — |
| Métricas de apoio | Prometheus | 9090 | Scrape HTTP |

**Fluxo de compra:** navegador → BFF Python → Orders Node.js → reserva no Catálogo Go (PostgreSQL / Redis) → cotação no Shipping .NET (PostgreSQL) → autorização no Payment Java (PostgreSQL) → gravação do pedido → publicação no RabbitMQ → Worker Python → emissão de etiqueta no Shipping .NET → atualização do pedido. Compras com múltiplos SKUs geram uma única cobrança fictícia e um único pedido, com itens associados.

O sistema simula autenticação e pagamentos, **não** coleta cartões, autentica usuários ou entrega mercadorias reais. Dados de nome e e-mail do formulário do checkout são meramente demonstrativos e não são enviados ao backend.

## Requisitos do laboratório

- Docker Engine e Docker Compose Plugin, ou Kubernetes local com `kubectl` e `kustomize`.
- Recomenda-se **8 GB de RAM disponíveis** e 4 CPUs virtuais, principalmente para compilar Java e .NET ao mesmo tempo; em máquinas menores, o primeiro build pode ser lento.
- Acesso à internet **apenas para baixar as imagens e bibliotecas no primeiro build**; os SVGs da loja estão no repositório. A interface usa fontes do sistema e não depende de downloads de terceiros para renderizar.
- Portas host: 8080 (loja), 9090 (Prometheus), 15672 (RabbitMQ), somente loopback. Serviços internos ficam acessíveis pela rede Compose.

## Docker Compose — primeira execução

```bash
cp .env.example .env
# Ajuste LAB_TOKEN se não desejar usar o valor didático padrão.
docker compose up -d --build
# O db-migrate precisa terminar antes que os serviços sejam iniciados.
docker compose ps

# A validação estática abaixo é OPCIONAL (requer PyYAML de scripts/requirements-dev.txt):
# python3 scripts/validate_project.py
python3 scripts/smoke_test.py
```

Acesse:

- **Loja:** <http://localhost:8080/>
- **Prometheus:** <http://localhost:9090/>
- **RabbitMQ Management:** <http://localhost:15672/> (credenciais padrão de laboratório `lab/labpass`, caso não alteradas no `.env`).

### Atualizar uma instalação existente sem apagar os pedidos

```bash
# na nova pasta mercadoflux-lab, com o mesmo nome de projeto Compose (mercadoflux)
docker compose up -d --build
# confira a migração antes de investigar erros de requisição
docker compose logs --tail=60 db-migrate
```

> Volumes Compose pertencem a um **nome de projeto Docker**. Este repositório declara `name: mercadoflux`; não altere o nome no primeiro upgrade se quiser reutilizar `mercadoflux_pgdata`. Faça backup para qualquer dado que precise preservar.

### Testar o fluxo completo

Na loja, adicione dois produtos ao carrinho, abra o checkout, use um **nome fictício**, um endereço de e-mail de exemplo, o CEP `58000000`, selecione entrega padrão e confirme. Em **Meus pedidos** acompanhe `queued` → `fulfilled` e o código de rastreio fictício `MFX...`.

Teste via CLI:

```bash
python3 scripts/smoke_test.py
python3 scripts/load_test.py --total 12 --parallel 3
# confira os logs dos serviços (sem traces inicialmente)
docker compose logs -f orders shipping worker
```

A carga cria pedidos fictícios no banco de laboratório e reduz estoque. Para gerar tráfego contínuo, use o novo gerador (não requer dependências Python externas):

```bash
python3 scripts/traffic_generator.py --mode mixed --rate 10 --conversion 30 --parallel 3 --continuous --auto-restock --backend compose
```

Pressione `Ctrl+C` para parar. Veja [o guia do gerador de tráfego](docs/gerador-de-trafego.md) para Kubernetes, perfis, limites, reposição manual e exemplos.

Os mecanismos de fault injection existentes e a página `/laboratorio` foram preservados, mas não são necessários para as aulas iniciais de APM. Mantenha os faults desligados para obter tráfego normal.

## Kubernetes local

A aplicação usa imagens locais `mercadoflux/*:2.0`. Em kind, carregue as imagens construídas previamente, ou publique-as em seu registry de laboratório:

```bash
# criar cluster (se não existir)
kind create cluster --name mercadoflux-lab
# construir imagens no Docker local
docker compose build
# enviar as imagens dos microsserviços ao kind
for service in web catalog orders payment shipping worker; do
  kind load docker-image mercadoflux/$service:2.0 --name mercadoflux-lab
done
kubectl apply -k k8s/base
kubectl wait -n mercadoflux --for=condition=complete job/db-migrate --timeout=240s
kubectl get pods -n mercadoflux
kubectl port-forward -n mercadoflux svc/web 8080:8000
```

Em caso de Pod reiniciado antes da migração estar pronta, aguarde o Job, depois confira `/health` e os logs. Os dados PostgreSQL do manifesto básico usam **`emptyDir`**; são descartados quando o Pod de banco é substituído. Isso é intencional para o laboratório, **não** uma topologia recomendada para produção. Em produção, bancos e filas exigem decisões explícitas de persistência, segurança, backup, alta disponibilidade e operação.

**Upgrade de um cluster já instalado:** o Kubernetes Job é imutável depois de criado. Para executar uma migração atualizada, faça `kubectl delete job db-migrate -n mercadoflux --ignore-not-found` antes de aplicar os manifests e espere a conclusão. O script de migração é idempotente. Não derrube o banco durante a atualização.

Para minikube/k3s, importe ou publique as mesmas imagens e ajuste o `imagePullPolicy` conforme necessário. Veja `docs/arquitetura.md`.

## Uso do Datadog — nas aulas, não na imagem padrão

A instalação inicial usa métricas Prometheus e logs locais. Os arquivos `compose.datadog.yaml`, `compose.datadog.ssi.yaml` e os patches em `k8s/apm-injection/` são pontos de partida para preencher durante as aulas. O Agent e a instrumentação devem ser configurados conforme as instruções do módulo, não são instalados pelo gerador de tráfego.

O RUM Browser SDK permanece opcional, ativado apenas com `RUM_CLIENT_TOKEN` e `RUM_APPLICATION_ID` — e nunca exige OpenTelemetry.

## Estrutura

```text
mercadoflux-lab/
├── compose.yaml                  # infraestrutura + 6 serviços da aplicação
├── compose.datadog.yaml          # arquivo de override a preencher nas aulas
├── compose.datadog.ssi.yaml      # arquivo de override a preencher nas aulas com uso do ssi
├── services/
│   ├── web/                      # FastAPI, storefront, painéis, SVG, JS/CSS
│   ├── catalog/                  # Go, PostgreSQL e Redis
│   ├── orders/                   # Node, checkout, multi-itens, fila
│   ├── payment/                  # Java / Spring Boot
│   ├── shipping/                 # .NET 10 / ASP.NET Core / Npgsql
│   └── worker/                   # Python / RabbitMQ / expedição .NET
├── infra/                        # init SQL, migração idempotente, Prometheus
├── k8s/apm-injection/            # overlays para instrumentação
├── k8s/base/                     # manifests + Job db-migrate
├── k8s/cluster/                  # arquivo de criação cluster kind
├── k8s/datadog/                  # configs do Datadog Agent
├── scripts/                      # smoke, carga, gerador, reposição e validação
└── docs/                         # arquitetura, guias e roteiros de aula
```

## Limitações e cuidados

- **É um simulador realista**, não uma loja pronta para operar em produção. Não possui conta de cliente real, gateway de pagamento verdadeiro, antifraude, autenticação ou regras fiscais completas.
- **Os comentários de tempo e métrica são metas didáticas, não SLAs garantidos**: comportamento muda de acordo com CPU, memória, IO e concorrência.
- **Dados de teste apenas**. Mantenha o acesso à área de laboratório restrito ao host local; no Kubernetes, utilize rede isolada e credenciais próprias (as credenciais de exemplo são públicas).
- Prometheus mostra métricas geradas pelo código e não equivale às APM Metrics do Datadog. A correlação de logs e traces exigirá injeção dos IDs pelos tracers no momento certo da aula.
- A loja gera SVGs localmente; não depende de imagens de produtos de terceiros.

## Licença

MIT. Consulte `LICENSE`.
