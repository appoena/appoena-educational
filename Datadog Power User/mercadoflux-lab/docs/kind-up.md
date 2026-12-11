# MercadoFlux — Implantação automatizada no Kubernetes (`kind-up.sh`)

O script `scripts/kind-up.sh` prepara um ambiente Kubernetes local com o kind, constrói as imagens dos seis microsserviços e implanta a configuração base do MercadoFlux. Seu objetivo é simplificar a preparação do laboratório para o módulo de APM do Datadog Power User.

## 1. Quando utilizar

- Na primeira implantação do MercadoFlux em Kubernetes.
- Para reconstruir o laboratório quando o cluster foi excluído.
- Para construir e importar novamente as imagens após alterações no código-fonte.
- Para preparar o ambiente base antes das aulas de instrumentação.

Se o cluster e as imagens já estiverem disponíveis e você precisar apenas aplicar os manifestos, não é necessário repetir todo o processo de build.

## 2. Pré-requisitos

- Bash, Docker em execução e Docker Compose v2 (`docker compose`).
- kind e kubectl instalados.
- Permissão para utilizar o Docker e acessar o cluster.
- Conexão com a internet ou imagens e dependências previamente disponíveis para o build.

Na raiz do projeto, confira:

```bash
docker info
docker compose version
kind version
kubectl version --client
```

## 3. Como executar

Na raiz do MercadoFlux:

```bash
bash scripts/kind-up.sh
```

O nome padrão do cluster é `mercadoflux-lab`. Para escolher outro nome ou utilizar um cluster kind existente:

```bash
KIND_CLUSTER=kind-cluster bash scripts/kind-up.sh
```

O nome informado em `KIND_CLUSTER` é o nome do cluster no kind, não o contexto do kubectl. Por exemplo:

| Nome do cluster | Contexto utilizado pelo kubectl |
| --- | --- |
| `mercadoflux-lab` | `kind-mercadoflux-lab` |
| `kind-cluster` | `kind-kind-cluster` |

O script não recebe opções de linha de comando; `KIND_CLUSTER` é uma variável de ambiente. O script também pode ser chamado de outro diretório por meio de seu caminho, pois muda internamente para a raiz do projeto.

## 4. O que acontece durante a execução

| Etapa | Comportamento |
| --- | --- |
| 1. Pré-requisitos | Verifica se os comandos `docker`, `kind` e `kubectl` existem. |
| 2. Cluster | Cria o cluster se ainda não existir; caso exista, reutiliza-o. |
| 3. Build | Executa `docker compose build` para Web, Catalog, Orders, Payment, Shipping e Worker. |
| 4. Importação | Carrega as seis imagens locais `mercadoflux/<serviço>:2.0` nos nós do kind. |
| 5. Migração | Tenta excluir o Job anterior `db-migrate`, caso exista. |
| 6. Deploy | Aplica `k8s/base` no contexto explícito `kind-<nome>`, utilizando Kustomize. |
| 7. Espera pelo banco | Aguarda a conclusão do Job `db-migrate` por até 240 segundos. |
| 8. Espera pelos serviços | Aguarda o rollout de cada um dos seis Deployments por até 180 segundos por serviço. |
| 9. Acesso | Exibe o comando de port-forward e o endereço do painel de laboratório. |

A base também define a infraestrutura utilizada pela aplicação: PostgreSQL, Redis, RabbitMQ e Prometheus. O build via Compose não inicia contêineres da loja no Docker Compose; as imagens construídas são usadas pelo Kubernetes.

**Atenção:** o script cria o cluster com `kind create cluster --name ...`, sem passar o arquivo `k8s/cluster/kind.yaml`. Portanto, utiliza a topologia padrão do kind (normalmente um único nó control-plane). Se desejar utilizar a configuração de um control-plane e dois workers fornecida no projeto, crie primeiro o cluster:

```bash
kind create cluster --name mercadoflux-lab --config k8s/cluster/kind.yaml
bash scripts/kind-up.sh
```

Faça isso somente se o cluster com esse nome ainda não existir.

## 5. Como acessar e validar a aplicação

Considerando o nome padrão do cluster:

```bash
kubectl --context kind-mercadoflux-lab -n mercadoflux get pods
kubectl --context kind-mercadoflux-lab -n mercadoflux get jobs
kubectl --context kind-mercadoflux-lab -n mercadoflux get svc
```

O Job `db-migrate` deve aparecer como concluído (`Complete`/`Completed`, dependendo do comando). Isso é esperado: ele não é um serviço que precisa ficar em execução.

Em um terminal, mantenha o port-forward aberto:

```bash
kubectl --context kind-mercadoflux-lab -n mercadoflux port-forward svc/web 8080:8000
```

Em outro terminal:

```bash
curl http://127.0.0.1:8080/health
python3 scripts/smoke_test.py
```

A loja estará disponível em <http://localhost:8080>.
Se a porta 8080 já estiver ocupada (por exemplo, pelo Docker Compose), use `8081:8000` no port-forward e informe `http://127.0.0.1:8081` ao smoke test. Substitua o contexto nos exemplos se tiver escolhido outro nome de cluster.

## 6. Relação com as aulas de Datadog APM

O script aplica somente `k8s/base`. Ele não instala o Datadog Agent, não configura tracers e não aplica os patches de `k8s/apm-injection`.

Depois de configurar o Agent e construir o overlay de instrumentação durante as aulas, aplique-o diretamente ao ambiente existente:

```bash
kubectl --context kind-mercadoflux-lab apply -k k8s/apm-injection
```

Não é necessário excluir a base antes. Mudanças no Pod Template dos Deployments provocam novos rollouts. Evite executar novamente `kind-up.sh` após instrumentar a aplicação sem avaliar as diferenças: ele reaplica a base, podendo remover configurações declarativas do overlay. O SSI e outros mecanismos de mutação podem ter comportamento adicional.

## 7. Atualizações e cuidados com os dados

As imagens usam a tag `2.0`. Reconstruir/importar uma imagem com a mesma tag não altera, por si só, o Pod Template. Se o código do Web foi modificado e a nova imagem já foi carregada no kind, por exemplo, reinicie o Deployment correspondente para recriar os pods:

```bash
kubectl --context kind-mercadoflux-lab -n mercadoflux rollout restart deployment/web
kubectl --context kind-mercadoflux-lab -n mercadoflux rollout status deployment/web
```

A migração é idempotente, mas não restaura o estoque consumido. Use `reset_stock.py` quando necessário (veja [gerador de tráfego](gerador-de-trafego.md)).

O PostgreSQL da configuração Kubernetes base utiliza `emptyDir`. Excluir o cluster ou substituir o Pod do banco pode apagar os dados do laboratório. Não utilize esses procedimentos apenas para aplicar a instrumentação ou repor estoque.

## 8. Problemas comuns

| Sintoma | O que verificar |
| --- | --- |
| `Ferramenta ausente` | Instalação e PATH do Docker, kind ou kubectl. |
| Erro no build | Mensagem do Docker, conexão, espaço em disco e dependências. |
| `ImagePullBackOff` | Se a imagem `:2.0` foi importada no cluster correto. |
| Timeout de migração | Logs do Job e estado do PostgreSQL. |
| Timeout de rollout | Eventos, estado e logs dos pods do serviço. |
| Não consegue acessar a loja | Port-forward ativo, contexto correto e porta local livre. |

```bash
kubectl --context kind-mercadoflux-lab -n mercadoflux logs job/db-migrate
kubectl --context kind-mercadoflux-lab -n mercadoflux get events --sort-by=.lastTimestamp
kubectl --context kind-mercadoflux-lab -n mercadoflux logs deployment/web
```

## 9. Próximos passos

- [Smoke test](smoke-test.md): verificar uma compra ponta a ponta.
- [Load test](load-test.md): gerar um volume definido de checkouts.
- [Gerador de tráfego](gerador-de-trafego.md): simular jornadas contínuas de usuários.
