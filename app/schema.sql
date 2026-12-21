PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS users (
 id INTEGER PRIMARY KEY, login TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
 role TEXT NOT NULL CHECK(role IN ('admin','agent','viewer'))
);
CREATE TABLE IF NOT EXISTS sessions (
 token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS clients (
 id INTEGER PRIMARY KEY, full_name TEXT NOT NULL CHECK(length(full_name) BETWEEN 2 AND 120),
 phone TEXT NOT NULL UNIQUE, email TEXT NOT NULL DEFAULT '',
 version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS products (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
 rate_bp INTEGER NOT NULL CHECK(rate_bp BETWEEN 1 AND 10000)
);
CREATE TABLE IF NOT EXISTS policies (
 id INTEGER PRIMARY KEY, number TEXT NOT NULL UNIQUE,
 client_id INTEGER NOT NULL REFERENCES clients(id), product_id INTEGER NOT NULL REFERENCES products(id),
 object_description TEXT NOT NULL, start_date TEXT NOT NULL, end_date TEXT NOT NULL CHECK(end_date>=start_date),
 sum_cents INTEGER NOT NULL CHECK(sum_cents>0), rate_bp INTEGER NOT NULL CHECK(rate_bp BETWEEN 1 AND 10000),
 premium_cents INTEGER NOT NULL CHECK(premium_cents>0),
 status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','active','cancelled')),
 created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS payments (
 id INTEGER PRIMARY KEY, policy_id INTEGER NOT NULL REFERENCES policies(id),
 amount_cents INTEGER NOT NULL CHECK(amount_cents>0), receipt TEXT NOT NULL UNIQUE,
 paid_date TEXT NOT NULL, created_by INTEGER NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS claims (
 id INTEGER PRIMARY KEY, policy_id INTEGER NOT NULL REFERENCES policies(id),
 event_date TEXT NOT NULL, description TEXT NOT NULL,
 requested_cents INTEGER NOT NULL CHECK(requested_cents>0),
 approved_cents INTEGER NOT NULL DEFAULT 0 CHECK(approved_cents>=0 AND approved_cents<=requested_cents),
 status TEXT NOT NULL DEFAULT 'registered' CHECK(status IN ('registered','approved','rejected','paid')),
 decision_note TEXT NOT NULL DEFAULT '', created_by INTEGER NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS audit_log (
 id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 action TEXT NOT NULL, entity TEXT NOT NULL, entity_id INTEGER NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_policies_client ON policies(client_id);
CREATE INDEX IF NOT EXISTS idx_payments_policy ON payments(policy_id);
CREATE INDEX IF NOT EXISTS idx_claims_policy ON claims(policy_id);
