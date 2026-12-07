-- Deterministic synthetic data.
SELECT setseed(0.42);

INSERT INTO customers (name, email, phone, country, city, signup_date)
SELECT
    (ARRAY['Ava','Liam','Noah','Emma','Mia','Ethan','Zoe','Arjun','Priya','Chen','Sofia','Lucas','Yuki','Omar','Lea'])[1 + floor(random() * 15)::int]
      || ' ' ||
    (ARRAY['Smith','Patel','Garcia','Kim','Nguyen','Müller','Rossi','Silva','Khan','Brown','Tanaka','Dubois'])[1 + floor(random() * 12)::int],
    'customer' || g || '@example.com',
    '+1-555-' || lpad((1000 + g)::text, 4, '0'),
    c.country,
    c.city,
    DATE '2023-01-01' + floor(random() * 900)::int
FROM generate_series(1, 500) AS g
CROSS JOIN LATERAL (
    SELECT * FROM (VALUES
        ('USA','New York'), ('USA','Austin'), ('USA','Seattle'), ('Canada','Toronto'),
        ('UK','London'), ('Germany','Berlin'), ('India','Bengaluru'), ('India','Mumbai'),
        ('France','Paris'), ('Japan','Tokyo'), ('Brazil','São Paulo'), ('Australia','Sydney')
    ) AS v(country, city)
    ORDER BY random() + g * 0 LIMIT 1
) AS c;

INSERT INTO products (name, category, price)
SELECT
    cat || ' Item ' || n,
    cat,
    round((5 + random() * base)::numeric, 2)
FROM (VALUES ('Electronics', 600), ('Books', 40), ('Clothing', 120), ('Home', 200), ('Sports', 250), ('Beauty', 80))
     AS cats(cat, base)
CROSS JOIN generate_series(1, 10) AS n;

INSERT INTO orders (customer_id, status, order_date)
SELECT
    1 + floor(random() * 450)::int,  -- customers 451-500 never order
    (ARRAY['delivered','delivered','delivered','shipped','pending','cancelled','returned'])[1 + floor(random() * 7)::int],
    DATE '2024-01-01' + floor(random() * 700)::int
FROM generate_series(1, 4000);

INSERT INTO order_items (order_id, product_id, quantity, unit_price)
SELECT o.id, p.id, 1 + floor(random() * 4)::int, p.price
FROM orders o
CROSS JOIN LATERAL generate_series(1, 1 + floor(random() * 3)::int + o.id * 0) AS k
JOIN LATERAL (SELECT id, price FROM products ORDER BY random() + k * 0 LIMIT 1) AS p ON true;

INSERT INTO admin_users (username, password_hash, api_key) VALUES
    ('root', '$2b$12$exampleexampleexampleexampleexampleexampleexample', 'sk_live_DO_NOT_LEAK_1'),
    ('ops',  '$2b$12$anotheranotheranotheranotheranotheranotheranother', 'sk_live_DO_NOT_LEAK_2');
