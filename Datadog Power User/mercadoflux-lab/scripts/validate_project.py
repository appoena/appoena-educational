#!/usr/bin/env python3
"""Checagens estáticas; não substituem build ou smoke test Docker."""
import ast
import pathlib
import shutil
import subprocess
import yaml

root=pathlib.Path(__file__).resolve().parents[1]
manifest=list(yaml.safe_load_all((root/'k8s/base/all.yaml').read_text()))
compose=yaml.safe_load((root/'compose.yaml').read_text())
required={'postgres','redis','rabbitmq','prometheus','web','catalog','orders','payment','shipping','worker'}
assert required.issubset(set(compose['services'])), 'Serviço faltando no compose'
ns={x['metadata']['name'] for x in manifest if x['kind']=='Deployment'}
assert required.issubset(ns), f'Serviços faltando no K8s: {required-ns}'
for obj in manifest:
    if obj['kind']=='Deployment' and obj['metadata']['name'] in {'web','catalog','orders','payment','shipping','worker'}:
        assert isinstance(obj['spec']['template']['spec']['containers'][0].get('env'), list), 'Overlay k8s/datadog exige array env'

for path in ['services/web/app.py','services/worker/worker.py','scripts/load_test.py', 'scripts/smoke_test.py',
             'scripts/traffic_generator.py', 'scripts/reset_stock.py', 'scripts/test_traffic_generator.py']:
    ast.parse((root/path).read_text())
for path in ['services/orders/server.js','services/web/static/store.js','services/web/static/lab.js']:
    if shutil.which('node'):
        subprocess.run(['node','--check',str(root/path)],check=True)
for path in [f'services/{x}/Dockerfile' for x in ['web','catalog','orders','payment','shipping','worker']]:
    assert (root/path).exists()
# A versão inicial NÃO pode conter instrumentação pré-instalada.
for path in [*root.glob('services/**/*'), root/'compose.yaml', root/'compose.datadog.yaml', root/'k8s/base/all.yaml']:
    if path.is_file() and path.suffix not in {'.md','.png'} and path.name not in {'go.sum'}:
        data=path.read_text(errors='ignore').lower()
        for forbidden in ('opentelemetry','otlp','jaeger','otel_'):
            assert forbidden not in data, f'Componente de tracing antigo encontrado: {path}: {forbidden}'
assert 'jaeger' not in compose['services']
scenarios=ast.parse((root/'services/web/app.py').read_text())
assert any(x['kind']=='Job' and x['metadata']['name']=='db-migrate' for x in manifest)
assert len(list((root/'services/web/static/assets').glob('*-*.svg'))) == 12
assert 'SHIPPING_URL' in (root/'compose.yaml').read_text()
assert 'shippingdb' in (root/'infra/migrate.sql').read_text()
assert 'shipping_label_error' in (root/'services/web/app.py').read_text()
assert 'TargetFramework>net10.0<' in (root/'services/shipping/Shipping.csproj').read_text()
assert 'Npgsql' in (root/'services/shipping/Shipping.csproj').read_text()
assert 'MapPost("/quotes"' in (root/'services/shipping/Program.cs').read_text()
assert 'MapPost("/shipments"' in (root/'services/shipping/Program.cs').read_text()
assert 'ASPNetCore' not in (root/'services/shipping/Dockerfile').read_text()
# Na edição do aluno os patches começam vazios; o overlay referencia a base.
overlay = yaml.safe_load((root/'k8s/apm-injection/kustomization.yaml').read_text())
assert '../base' in overlay['resources'], 'Overlay APM deve referenciar a base'
from reset_stock import original_stock
assert original_stock() == original_stock(root/'k8s/base/migrate.sql'), 'Estoques iniciais divergentes entre Compose e K8s'
assert all((root/'services/web/static/assets'/f'{sku}.svg').exists() for sku in [
   'BOOK-001','KIT-002','HEAD-003','MON-004','KEY-005','MOUSE-006',
   'CAM-007','SPEAK-008','WATCH-009','DESK-010','STAND-011','BAG-012'])
assert 'order_items' in (root/'infra/migrate.sql').read_text()
assert 'shippingdb' in (root/'infra/migrate.sql').read_text()
scenario_tree=ast.parse((root/'services/web/app.py').read_text())
scenario_assign=next(n for n in scenario_tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='SCENARIOS' for t in n.targets))
assert isinstance(scenario_assign.value,ast.Dict) and len(scenario_assign.value.keys)==19, 'Precisamos dos 19 cenários'

print('OK: YAML, K8s, Python, Node, 6 Dockerfiles, 12 artes, migracao e estrutura do laboratório (não certifica ausência de APM)')
print('NOTA: builds e execução distribuída exigem Docker e acesso a repositórios de dependências.')
