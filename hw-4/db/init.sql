CREATE USER orders PASSWORD 'orders_local';
CREATE USER payments PASSWORD 'payments_local';
CREATE DATABASE orders OWNER orders;
CREATE DATABASE payments OWNER payments;
REVOKE CONNECT ON DATABASE orders, payments FROM PUBLIC;

\connect orders
SET ROLE orders;
CREATE TABLE orders (
    id uuid PRIMARY KEY,
    user_id text NOT NULL,
    amount bigint NOT NULL CHECK (amount > 0),
    description text NOT NULL,
    status text NOT NULL CHECK (status IN ('NEW', 'FINISHED', 'CANCELLED')),
    reason text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX orders_user_idx ON orders (user_id, created_at, id);
CREATE TABLE outbox (
    id uuid PRIMARY KEY,
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz
);

\connect payments
SET ROLE payments;
CREATE TABLE accounts (
    user_id text PRIMARY KEY,
    balance bigint NOT NULL DEFAULT 0 CHECK (balance BETWEEN 0 AND 1000000000000000)
);
CREATE TABLE inbox (
    id uuid PRIMARY KEY,
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    processed_at timestamptz
);
CREATE TABLE payments (
    order_id uuid PRIMARY KEY,
    success boolean,
    reason text
);
CREATE TABLE outbox (
    id uuid PRIMARY KEY,
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz
);
