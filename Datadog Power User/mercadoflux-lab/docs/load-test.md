# MercadoFlux — Teste de carga (`load_test.py`)

O script `scripts/load_test.py` gera uma quantidade definida de compras fictícias concorrentes pela API do MercadoFlux. Ele é útil para produzir tráfego de checkout em um intervalo curto e observar o comportamento da aplicação instrumentada com Datadog APM.

## 1. Pré-requisitos

- Python 3 (somente bibliotecas nativas; não é necessário instalar dependências com `pip`).
- MercadoFlux em execução e catálogo inicializado.
- Acesso HTTP local à loja. Para Kubernetes, mantenha um port-forward ativo.
- Estoque suficiente do produto selecionado para o volume de compras desejado.

### Docker Compose

```bash
docker compose up -d
```

### Kubernetes (kind)

Em um terminal, execute o port-forward (ajuste o contexto conforme o seu cluster):

```bash
kubectl --context kind-mercadoflux-lab -n mercadoflux port-forward svc/web 8080:8000
```

Em outro terminal, na raiz do projeto, execute os exemplos deste guia. O script utiliza a mesma API HTTP nos dois ambientes; não precisa saber se a aplicação está em Compose ou Kubernetes.

## 2. Como executar

```bash
python3 scripts/load_test.py
```

Sem argumentos, o script envia 20 requisições de checkout do produto `BOOK-001`, com até 5 requisições simultâneas.

Para personalizar:

```bash
python3 scripts/load_test.py --total 30 --parallel 3
```

## 3. Parâmetros disponíveis

| Parâmetro | Padrão | Finalidade |
| --- | --- | --- |
| `--url` | `http://127.0.0.1:8080` | Endereço HTTP local da aplicação. Use `localhost` ou `127.0.0.1` com uma porta explícita. |
| `--total` | `20` | Total de requisições a enviar (1 a 1.000). |
| `--parallel` | `5` | Número máximo de requisições simultâneas (1 a 50). |
| `--sku` | `BOOK-001` | Produto utilizado em todas as compras daquela execução. |
| `--same-idempotency-key` | Desativado | Reutiliza uma chave de idempotência para simular requisições repetidas. |
| `--help` | — | Exibe a ajuda do script. |

Os limites de total e concorrência são definidos pelo próprio script para o laboratório, não pelo PostgreSQL. O script foi projetado para endpoints locais. Não o utilize contra ambientes externos ou de produção.

## 4. Como funciona

1. O script cria um conjunto de tarefas com `ThreadPoolExecutor`.
2. Cada tarefa envia `POST /api/checkout` para o serviço Web, solicitando uma unidade do SKU informado.
3. Por padrão, cada requisição possui uma chave de idempotência única (UUID).
4. O Web encaminha o checkout ao Orders. Conforme o resultado das etapas, a compra pode envolver reserva de estoque no Catalog, frete no Shipping, pagamento no Payment, persistência no PostgreSQL e publicação no RabbitMQ.
5. O Worker realiza o processamento assíncrono após o checkout, quando a mensagem é publicada com sucesso.
6. O script registra o código HTTP e o tempo de resposta de cada requisição, depois imprime o resumo final.

O script usa um timeout de 10 segundos nas operações HTTP. Ele não consulta o pedido depois do checkout nem aguarda sua expedição. Um HTTP 200 significa que a API Web respondeu com sucesso, não que o Worker terminou o processamento.

### Entendendo a concorrência

Com `--total 30 --parallel 3`, são programadas 30 requisições e até três podem estar em andamento ao mesmo tempo. Assim que uma termina, outra pode começar. Não são três requisições por segundo: o throughput depende da latência e da capacidade do ambiente. O script não impõe uma taxa fixa de requisições por segundo.

## 5. Exemplos de uso

```bash
# Carga inicial leve
python3 scripts/load_test.py --total 10 --parallel 2

# Lote de compras concorrentes
python3 scripts/load_test.py --total 50 --parallel 5

# Comprar outro produto
python3 scripts/load_test.py --total 20 --parallel 3 --sku KIT-002

# Utilizar outra porta local
python3 scripts/load_test.py --url http://127.0.0.1:8081 --total 20 --parallel 3
```

### Repetição de uma mesma requisição (idempotência)

```bash
python3 scripts/load_test.py --total 10 --parallel 1 --same-idempotency-key
```

O script reutiliza a mesma chave durante essa execução. Em condições normais, se a primeira compra for registrada com sucesso, as solicitações seguintes deverão encontrar o pedido existente e reutilizar seu identificador. A execução sequencial facilita observar esse comportamento. Não utilize esse modo para gerar dez compras independentes ou para testar o fluxo completo de todas as transações. Sob concorrência, esse teste não comprova por si só a ausência de condições de corrida.

## 6. Interpretando a saída

Exemplo ilustrativo de uma execução com 20 requisições (os tempos e resultados reais dependem do ambiente):

```json
{
  "total": 20,
  "parallel": 5,
  "status_counts": {"200": 18, "409": 2},
  "mean_seconds": 0.35,
  "max_seconds": 0.72,
  "wall_seconds": 1.68
}
```

| Campo | Significado |
| --- | --- |
| `total` | Quantidade de requisições programadas. |
| `parallel` | Concorrência máxima configurada. |
| `status_counts` | Contagem de respostas por código HTTP; `0` indica erro de conexão/timeout tratado pelo script, não um status HTTP real. |
| `mean_seconds` | Tempo médio das requisições, incluindo as que falharam. |
| `max_seconds` | Maior tempo individual observado. Não é p95. |
| `wall_seconds` | Tempo total do lote, incluindo a execução concorrente. |

Depois do JSON, o script mostra uma amostra de até dez resultados na ordem de conclusão, com status, tempo e identificador do pedido ou trecho da mensagem de erro.

No exemplo, 18 de 20 requisições retornaram HTTP 200, uma taxa HTTP de sucesso de 90%. Os dois HTTP 409 precisam ser investigados; por exemplo, podem indicar estoque insuficiente. O Web retorna normalmente HTTP 200 no checkout, mesmo que o Orders internamente responda HTTP 201 na criação do pedido.

O script apresenta resultados, mas não define critérios de aprovação nem retorna automaticamente erro de processo apenas porque houve respostas HTTP 4xx/5xx.

## 7. Estoque: o que acontece após várias execuções?

As compras usam o estoque real do laboratório. `BOOK-001` tem inicialmente 100 unidades; `8900` é seu preço em centavos (R$ 89,00), não a capacidade do banco. Se todas as reservas forem bem-sucedidas, uma execução de 30 compras consome 30 unidades. Novas execuções continuam utilizando o estoque restante.

Se o estoque acabar, o checkout pode retornar HTTP 409 com `INVENTORY_FAILURE`. Não é necessário excluir o banco ou recriar os contêineres.

### Consultar e repor o estoque — Docker Compose

```bash
python3 scripts/reset_stock.py --backend compose
python3 scripts/reset_stock.py --backend compose --apply
```

### Consultar e repor o estoque — Kubernetes

```bash
python3 scripts/reset_stock.py --backend k8s --context kind-mercadoflux-lab
python3 scripts/reset_stock.py --backend k8s --context kind-mercadoflux-lab --apply
```

Sem `--apply`, apenas consulta. Com `--apply`, restaura os produtos abaixo de seu estoque original, sem reduzir excedentes ou apagar pedidos. O `load_test.py` não realiza reposição automaticamente. Para cargas prolongadas, utilize o [gerador de tráfego](gerador-de-trafego.md), que possui reposição opcional.

## 8. Aplicação nas aulas de APM

Com a instrumentação configurada, execute um lote e observe no Datadog:

- Throughput, erros e latência dos endpoints de checkout em APM Metrics.
- Traces distribuídos e dependências entre os serviços no Service Map.
- Spans de operações HTTP, SQL e mensageria, conforme a instrumentação suportada.
- Logs e Runtime Metrics durante a carga, se os recursos tiverem sido habilitados.
- Efeitos das configurações de amostragem e indexação no Trace Explorer.

A quantidade de requisições do script não corresponde necessariamente à quantidade de traces ingeridos ou indexados. A instrumentação, a propagação de contexto, o processamento assíncrono e as regras de amostragem influenciam o resultado.

Comece com volumes pequenos, mantenha os cenários de falhas desligados e aumente a concorrência gradualmente. O script não mede sessões RUM, não abre um navegador, não calcula percentis e não é um benchmark de produção.

## 9. Qual script utilizar?

| Objetivo | Script |
| --- | --- |
| Validar uma compra completa até a expedição | [smoke_test.py](smoke-test.md) |
| Gerar um lote definido de checkouts concorrentes | `load_test.py` |
| Simular jornadas variadas e tráfego contínuo, com reposição opcional | [traffic_generator.py](gerador-de-trafego.md) |
