-- Idempotent migrations: applied on first startup AND when upgrading an existing volume.
-- The project uses fictitious test data only.
SELECT 'CREATE DATABASE shippingdb' WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'shippingdb') \gexec
\connect catalogdb
ALTER TABLE products ADD COLUMN IF NOT EXISTS category TEXT NOT NULL DEFAULT 'Tecnologia';
ALTER TABLE products ADD COLUMN IF NOT EXISTS description TEXT NOT NULL DEFAULT 'Produto selecionado para o seu dia a dia.';
ALTER TABLE products ADD COLUMN IF NOT EXISTS rating NUMERIC(2,1) NOT NULL DEFAULT 4.7;
ALTER TABLE products ADD COLUMN IF NOT EXISTS review_count INTEGER NOT NULL DEFAULT 80;
ALTER TABLE products ADD COLUMN IF NOT EXISTS badge TEXT NOT NULL DEFAULT '';
INSERT INTO products(sku,name,price_cents,stock,category,description,rating,review_count,badge) VALUES
('BOOK-001','Arquitetura de Microsserviços',8900,100,'Livros','Fundamentos e padrões para aplicações distribuídas escaláveis.',4.9,286,'Mais vendido'),
('KIT-002','Kit Maker IoT Pro',21900,45,'Tecnologia','Um laboratório compacto de sensores, eletrônica e automação.',4.8,142,'Novidade'),
('HEAD-003','Headset Studio Wireless',15900,70,'Áudio','Som nítido, microfone com redução de ruído e conforto prolongado.',4.7,324,'Oferta'),
('MON-004','Monitor UltraWide 29 polegadas',129900,20,'Computadores','Mais espaço para criar, programar e trabalhar em múltiplas janelas.',4.9,93,'Destaque'),
('KEY-005','Teclado Mecânico Aurora TKL',34900,37,'Acessórios','Switches responsivos, estrutura robusta e iluminação personalizável.',4.8,216,'Mais vendido'),
('MOUSE-006','Mouse Precision Pro',18900,85,'Acessórios','Sensor de alta precisão e ergonomia para longas jornadas.',4.8,407,'Oferta'),
('CAM-007','Webcam Vision 4K',42900,28,'Computadores','Videoconferências com detalhes nítidos e enquadramento amplo.',4.6,121,''),
('SPEAK-008','Speaker Pulse Mini',26900,33,'Áudio','Áudio envolvente em um formato compacto e moderno.',4.7,156,'Novidade'),
('WATCH-009','Smartwatch Active S',79900,24,'Tecnologia','Seu cotidiano conectado com notificações e monitoramento de atividades.',4.8,202,'Destaque'),
('DESK-010','Luminária Halo Desk',22900,60,'Casa e Escritório','Iluminação ajustável e design minimalista para sua mesa.',4.9,179,''),
('STAND-011','Suporte Ergonômico Lift',13900,90,'Casa e Escritório','Elevação estável para notebooks com ventilação e postura confortável.',4.7,300,'Oferta'),
('BAG-012','Mochila Urban Tech',31900,40,'Casa e Escritório','Organização inteligente, bolso acolchoado e tecido resistente.',4.8,256,'Novidade')
ON CONFLICT (sku) DO UPDATE SET
  name = EXCLUDED.name,
  price_cents = EXCLUDED.price_cents,
  category = EXCLUDED.category,
  description = EXCLUDED.description,
  rating = EXCLUDED.rating,
  review_count = EXCLUDED.review_count,
  badge = EXCLUDED.badge;
\connect ordersdb
CREATE TABLE IF NOT EXISTS order_items (
    order_id TEXT NOT NULL REFERENCES orders(id),
    sku TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    unit_price_cents INTEGER NOT NULL,
    PRIMARY KEY(order_id,sku)
);
ALTER TABLE orders ADD COLUMN IF NOT EXISTS shipping_cents INTEGER NOT NULL DEFAULT 0;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS shipping_method TEXT NOT NULL DEFAULT 'standard';
ALTER TABLE orders ADD COLUMN IF NOT EXISTS postal_code TEXT NOT NULL DEFAULT '58000000';
ALTER TABLE orders ADD COLUMN IF NOT EXISTS tracking_code TEXT;
\connect shippingdb
CREATE TABLE IF NOT EXISTS shipping_quotes (
    id BIGSERIAL PRIMARY KEY,
    sku TEXT NOT NULL, quantity INTEGER NOT NULL,
    postal_code TEXT NOT NULL, shipping_method TEXT NOT NULL,
    shipping_cents INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS shipping_quotes_postal_idx ON shipping_quotes(postal_code,created_at);
CREATE TABLE IF NOT EXISTS shipments (
    id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL UNIQUE,
    sku TEXT NOT NULL,
    postal_code TEXT NOT NULL,
    shipping_method TEXT NOT NULL,
    tracking_code TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'label_created',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
