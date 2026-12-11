#!/usr/bin/env python3
"""Testes locais sem Docker: servidor HTTP e interface administrativa simulados."""
import contextlib
import io
import json
import subprocess
import sys
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import traffic_generator as tg
from reset_stock import ROOT, StockManager, original_stock


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_json(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.server.events.append((self.path, None))
        if self.path == '/health':
            self.send_json(200, {'status': 'ok', 'service': 'mercadoflux-web'})
        elif self.path == '/api/products':
            self.send_json(200, [{'sku': 'BOOK-001', 'stock': 100, 'price_cents': 8900},
                                 {'sku': 'MON-004', 'stock': 20, 'price_cents': 129900}])
        elif self.path.startswith('/api/orders/'):
            self.send_json(200, {'status': 'fulfilled', 'tracking_code': 'MFXTEST'})
        else:
            self.send_json(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.events.append((self.path, body))
        if self.path == '/api/shipping/quote':
            self.send_json(200, {'shipping_cents': 500})
        elif self.path == '/api/checkout':
            self.send_json(self.server.checkout_status, {'order_id': str(uuid.uuid4()), 'status': 'queued'})
        else:
            self.send_json(404, {})


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.events = []
        self.server.checkout_status = 201
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def args(self, *args):
        return tg.parse_args(['--url', self.url, *args])

    def test_browse_has_no_writes(self):
        stats = tg.Stats(100)
        tg.journey(self.args('--mode', 'browse'), stats, threading.Event())
        self.assertEqual([x[0] for x in self.server.events], ['/api/products'])
        self.assertEqual(stats.snapshot()[0]['browse_only'], 1)

    def test_full_checkout_and_fulfillment(self):
        stats = tg.Stats(10)
        args = self.args('--mode', 'full')
        for _ in range(2):
            tg.journey(args, stats, threading.Event())
        data = stats.snapshot()[0]
        self.assertEqual(data['fulfilled'], 2)
        self.assertEqual(data['checkout_ok'], 2)
        purchases = [b for path, b in self.server.events if path == '/api/checkout']
        self.assertEqual(len({x['idempotency_key'] for x in purchases}), 2)
        for purchase in purchases:
            self.assertTrue(1 <= len(purchase['items']) <= 3)
            self.assertEqual(len({x['sku'] for x in purchase['items']}), len(purchase['items']))
            self.assertIn(purchase['shipping_method'], ['standard', 'express'])
            self.assertRegex(purchase['postal_code'], r'^\d{8}$')

    def test_mixed_abandons_after_quote(self):
        stats = tg.Stats(10)
        with patch('traffic_generator.random.random', return_value=.1):
            tg.journey(self.args('--conversion', '0'), stats, threading.Event())
        self.assertEqual(stats.snapshot()[0]['abandoned_after_quote'], 1)
        self.assertNotIn('/api/checkout', [p for p, _ in self.server.events])

    def test_checkout_error_not_retried(self):
        self.server.checkout_status = 409
        stats = tg.Stats(10)
        tg.journey(self.args('--mode', 'full'), stats, threading.Event())
        data, codes, _, _ = stats.snapshot()
        self.assertEqual(data['checkout_errors'], 1)
        self.assertEqual(codes['checkout:409'], 1)
        self.assertEqual(data['checkout_attempts'], 1)
        self.assertNotIn('fulfilled', data)

    def test_checkout_cap_under_concurrency(self):
        args = self.args('--mode', 'full', '--rate', '300', '--parallel', '3', '--max-checkouts', '1', '--duration', '8')
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(tg.run(args), 0)
        self.assertEqual(sum(p == '/api/checkout' for p, _ in self.server.events), 1)
        self.assertIn('limite de checkouts', stream.getvalue())

    def test_paced_browse_and_duration(self):
        args = self.args('--mode', 'browse', '--rate', '120', '--duration', '1.6')
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(tg.run(args), 0)
        count = sum(p == '/api/products' for p, _ in self.server.events)
        self.assertTrue(3 <= count <= 4, count)

    def test_sigint_stops_continuous_process(self):
        proc = subprocess.Popen([sys.executable, str(ROOT / 'scripts/traffic_generator.py'), '--url', self.url,
                                 '--mode', 'browse', '--rate', '300', '--continuous'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 5
            while not any(p == '/api/products' for p, _ in self.server.events) and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertTrue(any(p == '/api/products' for p, _ in self.server.events))
            proc.send_signal(tg.signal.SIGINT)
            out, err = proc.communicate(timeout=5)
            self.assertEqual(proc.returncode, 0, err)
            self.assertIn('interrompido', out)
            self.assertIn('Resumo final', out)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()


class StockTests(unittest.TestCase):
    def test_originals_match_both_deployments(self):
        seeds = original_stock()
        self.assertEqual(seeds, original_stock(ROOT / 'k8s/base/migrate.sql'))
        self.assertEqual(len(seeds), 12)
        self.assertEqual((seeds['BOOK-001'], seeds['MON-004'], seeds['KIT-002']), (100, 20, 45))

    def test_restock_conditional_sql_and_compose_command(self):
        stock = StockManager('compose')
        with patch('reset_stock.subprocess.run', return_value=subprocess.CompletedProcess([], 0, 'BOOK-001|100\nKIT-002|45\n', '')) as run:
            self.assertEqual(stock.replenish(), {'BOOK-001': 100, 'KIT-002': 45})
            cmd = run.call_args.args[0]
            sql = run.call_args.kwargs['input']
            self.assertIn('postgres', cmd)
            self.assertIn('-T', cmd)
            self.assertIn('p.stock < LEAST(seed.original, 20)', sql)
            self.assertIn("('MON-004', 20)", sql)
            self.assertNotIn('INSERT', sql)
            self.assertNotIn('DELETE', sql)
            self.assertIn("SET lock_timeout='2s'", sql)

    def test_k8s_explicit_context_and_manual_restock(self):
        stock = StockManager('k8s', 'kind-test', 'mercadoflux')
        with patch.object(stock, '_sql', return_value='') as sql:
            stock.replenish(all_below_original=True)
            self.assertIn('p.stock < seed.original', sql.call_args.args[0])
        self.assertEqual(stock.command[:7], ['kubectl', '--context', 'kind-test', '-n', 'mercadoflux', 'exec', '-i'])

    def test_missing_catalog_stops(self):
        stock = StockManager('compose')
        with patch.object(stock, '_sql', return_value='BOOK-001|0'):
            with self.assertRaises(RuntimeError):
                stock.status()

    def test_periodic_restock_and_failure(self):
        args = tg.parse_args(['--auto-restock', '--backend', 'compose'])
        stats = tg.Stats(100)
        stop, done = threading.Event(), threading.Event()
        stock = StockManager('compose')
        with patch.object(done, 'wait', side_effect=[False, False]), patch.object(stock, 'replenish', side_effect=[{'BOOK-001': 100}, RuntimeError('test')]), contextlib.redirect_stdout(io.StringIO()):
            tg.restock_loop(stock, args, stats, stop, done)
        self.assertTrue(stop.is_set())
        self.assertEqual(stats.snapshot()[0]['restocked_skus'], 1)
        self.assertEqual(stats.snapshot()[0]['restock_errors'], 1)

    def test_cli_rejects_remote_and_missing_context(self):
        for args in (['--url', 'http://evil.example:8080'], ['--url', 'http://localhost:8080@evil.example:80'],
                     ['--auto-restock', '--backend', 'k8s'], ['--rate', '301'], ['--duration', 'nan'],
                     ['--mode', 'browse', '--auto-restock', '--backend', 'compose']):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                tg.parse_args(args)


if __name__ == '__main__':
    unittest.main()
