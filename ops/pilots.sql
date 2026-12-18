CREATE TABLE IF NOT EXISTS enquiries (
  id TEXT PRIMARY KEY,
  submitted_utc TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  role TEXT NOT NULL CHECK(role IN ('advertiser','station')),
  email TEXT NOT NULL,
  station TEXT NOT NULL,
  schedule TEXT NOT NULL,
  budget TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'new',
  request_hash TEXT NOT NULL,
  day_key TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS enquiry_limits ON enquiries(day_key);
