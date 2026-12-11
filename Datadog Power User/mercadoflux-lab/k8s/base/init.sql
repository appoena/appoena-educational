CREATE DATABASE catalogdb;
CREATE DATABASE ordersdb;
CREATE DATABASE paymentsdb;
\connect catalogdb
CREATE TABLE products (sku TEXT PRIMARY KEY, name TEXT NOT NULL, price_cents INT NOT NULL CHECK (price_cents > 0), stock INT NOT NULL CHECK (stock >= 0));
INSERT INTO products(sku,name,price_cents,stock) VALUES
 ('BOOK-001','Livro: Arquitetura de Microsserviços',8900,100),
 ('KIT-002','Kit de Desenvolvimento IoT',21900,45),
 ('HEAD-003','Headset para Trabalho Remoto',15900,70),
 ('MON-004','Monitor para Home Office',129900,20);
\connect ordersdb
CREATE TABLE orders (id TEXT PRIMARY KEY, idempotency_key TEXT NOT NULL UNIQUE, sku TEXT NOT NULL, quantity INT NOT NULL, amount_cents INT NOT NULL, status TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE INDEX orders_status_idx ON orders(status);
\connect paymentsdb
CREATE TABLE charges (id TEXT PRIMARY KEY, order_id TEXT NOT NULL UNIQUE, amount_cents INT NOT NULL, status TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now());
