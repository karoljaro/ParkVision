REVOKE CREATE ON SCHEMA public FROM PUBLIC;
SELECT format('CREATE ROLE parkvision_public LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS', :'public_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname='parkvision_public') \gexec
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC',current_database()) \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO parkvision_public',current_database()) \gexec
GRANT USAGE ON SCHEMA public TO parkvision_public;
GRANT SELECT ON parkings,map_projections,slot_memberships,access_points,"__EFMigrationsHistory" TO parkvision_public;

GRANT SELECT ON areas TO parkvision_public;
