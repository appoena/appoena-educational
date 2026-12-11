#!/usr/bin/env python3
"""Consulta e reposição do estoque didático, sem criar produtos ou apagar pedidos."""
import argparse
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def original_stock(path=ROOT / 'infra/migrate.sql'):
    """Lê os valores originais do INSERT de produtos, não o estoque em execução."""
    text = path.read_text(encoding='utf-8')
    block = re.search(r'INSERT INTO products\([^\n]+\) VALUES\s*(.*?)\s*ON CONFLICT', text, re.S | re.I)
    if not block:
        raise ValueError('INSERT de produtos não encontrado na migração')
    rows = re.findall(r"^\s*\('([A-Z0-9-]+)','(?:[^']|'')*',\s*\d+,\s*(\d+),", block.group(1), re.M)
    values = {sku: int(stock) for sku, stock in rows}
    if len(rows) != 12 or len(values) != 12 or min(values.values()) < 1:
        raise ValueError('Esperados os 12 SKUs originais com estoque positivo')
    return values


def add_backend_args(parser):
    parser.add_argument('--backend', choices=('compose', 'k8s'), help='Ambiente do PostgreSQL')
    parser.add_argument('--context', help='Contexto kubectl (obrigatório com backend k8s)')
    parser.add_argument('--namespace', default='mercadoflux', help='Namespace Kubernetes (padrão: mercadoflux)')


class StockManager:
    def __init__(self, backend, context=None, namespace='mercadoflux'):
        self.baseline = original_stock()
        if backend == 'compose':
            prefix = ['docker', 'compose', '--project-directory', str(ROOT), '-f', str(ROOT / 'compose.yaml'),
                      'exec', '-T', 'postgres']
        elif backend == 'k8s' and context:
            prefix = ['kubectl', '--context', context, '-n', namespace, 'exec', '-i', 'deployment/postgres', '-c', 'postgres', '--']
        else:
            raise ValueError('Informe --backend compose ou --backend k8s --context NOME')
        # As credenciais são lidas DENTRO do contêiner, nunca passadas pelo host.
        self.command = prefix + ['sh', '-ec', 'PGPASSWORD="${POSTGRES_PASSWORD:-}" exec psql -X -w -h 127.0.0.1 '
                                '-U "${POSTGRES_USER:-lab}" -d catalogdb -v ON_ERROR_STOP=1 -qAt -F "|"']
        self.target = backend if backend == 'compose' else f'{context}/{namespace}'

    def _sql(self, sql):
        try:
            result = subprocess.run(self.command, input=sql, text=True, capture_output=True, timeout=15,
                                    cwd=ROOT, check=True)
        except FileNotFoundError as exc:
            raise RuntimeError(f'Ferramenta ausente: {self.command[0]}') from exc
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError('Tempo limite ao acessar PostgreSQL') from exc
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(f'PostgreSQL/exec falhou: {(exc.stderr or "sem detalhes").strip()[:500]}') from exc
        return result.stdout.strip()

    def status(self):
        output = self._sql("SET statement_timeout='5s'; SELECT sku, stock FROM products ORDER BY sku;")
        actual = {sku: int(stock) for sku, stock in (line.split('|') for line in output.splitlines())}
        missing = self.baseline.keys() - actual.keys()
        if missing:
            raise RuntimeError('Catálogo incompleto; confira db-migrate: ' + ', '.join(sorted(missing)))
        return {sku: actual[sku] for sku in self.baseline}

    def replenish(self, threshold=20, *, all_below_original=False):
        if not 1 <= threshold <= 10000:
            raise ValueError('Limite de estoque inválido')
        values = ', '.join(f"('{sku}', {stock})" for sku, stock in self.baseline.items())
        # UPDATE condicional atômico: não sobrescreve estoque acima do original,
        # não insere produtos, não altera nenhum outro atributo.
        cutoff = 'seed.original' if all_below_original else f'LEAST(seed.original, {threshold})'
        sql = f"""SET lock_timeout='2s'; SET statement_timeout='5s';
UPDATE products AS p SET stock = seed.original
FROM (VALUES {values}) AS seed(sku, original)
WHERE p.sku = seed.sku AND p.stock < {cutoff}
RETURNING p.sku, p.stock;"""
        output = self._sql(sql)
        return {sku: int(stock) for sku, stock in (line.split('|') for line in output.splitlines())}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    add_backend_args(p)
    p.add_argument('--apply', action='store_true', help='Repor SKUs abaixo do estoque original (sem reduzir excedentes)')
    args = p.parse_args()
    if not args.backend or (args.backend == 'k8s' and not args.context):
        p.error('Informe --backend compose ou --backend k8s --context NOME')
    try:
        stock = StockManager(args.backend, args.context, args.namespace)
        print(f'Ambiente: {stock.target}')
        print(f'{"SKU":12} {"Atual":>8} {"Original":>8}')
        for sku, current in stock.status().items():
            print(f'{sku:12} {current:8} {stock.baseline[sku]:8}')
        if args.apply:
            updated = stock.replenish(all_below_original=True)
            print(f'Reposição concluída: {len(updated)} SKU(s). {updated}')
        else:
            print('Somente consulta. Use --apply para repor o estoque.')
    except (RuntimeError, ValueError, OSError) as exc:
        p.exit(1, f'Erro: {exc}\n')


if __name__ == '__main__':
    main()
