\set ON_ERROR_STOP on
\timing on
SELECT version(),postgis_full_version();
CREATE SCHEMA m20;
SET search_path=m20,public;
-- Disposable size experiment; no production schema/migrations.
CREATE TABLE renewals(parking text NOT NULL,slot integer NOT NULL,seq bigint NOT NULL,at timestamptz NOT NULL,deadline timestamptz NOT NULL,state smallint NOT NULL,revision integer NOT NULL);
SELECT pg_current_wal_insert_lsn() AS wal_start \gset
INSERT INTO renewals SELECT 'p'||(slot/100),slot,seq,'2026-12-10 00:00Z'::timestamptz+seq*interval '1 second','2026-12-10 00:00Z'::timestamptz+(seq+5)*interval '1 second',CASE WHEN seq<600 THEN 1 ELSE 2 END,1 FROM generate_series(1,1000) slot CROSS JOIN generate_series(0,1199) seq;
CREATE INDEX ON renewals(parking,slot,at);
ANALYZE renewals;
SELECT count(*) AS rows,pg_table_size('renewals') AS table_bytes,pg_indexes_size('renewals') AS index_bytes,pg_total_relation_size('renewals') AS total_bytes,pg_wal_lsn_diff(pg_current_wal_insert_lsn(),:'wal_start') AS wal_bytes FROM renewals;
-- Coalesce only CONTINUOUS observed intervals with identical semantic dimensions.
-- Here synthetic renewals overlap, no gaps; production keeps renewals until verification.
CREATE TABLE intervals AS WITH groups AS (SELECT parking,slot,state,revision,min(at) AS start_at,max(deadline) AS raw_end FROM renewals GROUP BY parking,slot,state,revision) SELECT parking,slot,state,revision,start_at,least(raw_end,lead(start_at,1,raw_end) OVER(PARTITION BY parking,slot ORDER BY start_at)) AS end_at FROM groups;
CREATE INDEX ON intervals(parking,slot,start_at);
SELECT count(*) AS rows,pg_total_relation_size('intervals') AS total_bytes FROM intervals;
EXPLAIN (ANALYZE,BUFFERS) SELECT parking,state,sum(extract(epoch from end_at-start_at)) FROM intervals GROUP BY parking,state;
-- Daily/hourly summaries sized over explicit synthetic intervals; not M2.3 implementation.
CREATE TABLE hourly(parking text,slot integer,bucket timestamptz,revision int,free_us bigint,occupied_us bigint,unknown_us bigint,stale_us bigint,coverage_us bigint,algorithm int,PRIMARY KEY(parking,slot,bucket,revision,algorithm));
INSERT INTO hourly SELECT 'p'||(s/100),s,'2026-12-01Z'::timestamptz+h*interval '1 hour',1,1800000000,1200000000,500000000,100000000,3000000000,1 FROM generate_series(1,1000) s CROSS JOIN generate_series(0,167) h;
SELECT count(*) AS rows,pg_total_relation_size('hourly') AS total_bytes FROM hourly;
CREATE TABLE daily(LIKE hourly INCLUDING ALL);
INSERT INTO daily SELECT parking,slot,date_trunc('day',bucket,'UTC'),revision,sum(free_us),sum(occupied_us),sum(unknown_us),sum(stale_us),sum(coverage_us),algorithm FROM hourly GROUP BY parking,slot,date_trunc('day',bucket,'UTC'),revision,algorithm;
SELECT count(*) AS rows,pg_total_relation_size('daily') AS total_bytes FROM daily;
-- Inbox + projection + history/outbox atomic commit boundary experiment.
CREATE TABLE authority(parking text PRIMARY KEY,generation bigint,run text);
INSERT INTO authority VALUES('p',1,'run');
CREATE TABLE inbox(parking text,seq bigint,hash bytea,PRIMARY KEY(parking,seq));
CREATE TABLE facts(parking text,seq bigint,PRIMARY KEY(parking,seq));
BEGIN;
SELECT * FROM authority WHERE parking='p' FOR UPDATE;
INSERT INTO inbox VALUES('p',1,decode(repeat('ab',32),'hex'));
INSERT INTO facts VALUES('p',1);
ROLLBACK;
SELECT (SELECT count(*) FROM inbox)=0 AND (SELECT count(*) FROM facts)=0 AS rollback_atomic;
BEGIN;
SELECT * FROM authority WHERE parking='p' AND generation=1 AND run='run' FOR UPDATE;
INSERT INTO inbox VALUES('p',1,decode(repeat('ab',32),'hex'));
INSERT INTO facts VALUES('p',1);
COMMIT;
SELECT hash=decode(repeat('ab',32),'hex') AS duplicate_same_hash,hash<>decode(repeat('cd',32),'hex') AS conflict_different_hash FROM inbox WHERE parking='p' AND seq=1;
BEGIN;
UPDATE authority SET generation=2,run='new' WHERE parking='p';
COMMIT;
SELECT NOT EXISTS(SELECT 1 FROM authority WHERE parking='p' AND generation=1 AND run='run') AS old_writer_fenced;
