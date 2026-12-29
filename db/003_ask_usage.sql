-- How many questions POST /ask has taken today (src/ask_limit.py). One row per UTC day, no question text.
-- Safe to run twice, and safe to run while the previous release is live.
CREATE TABLE IF NOT EXISTS ask_usage (
    day   date PRIMARY KEY,
    calls integer NOT NULL
);
