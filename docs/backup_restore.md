# Database Backup and Restore (NFR-07)

Responsible member: Muhammed Ahmet Sadi Kerimi

The commands below use the PostgreSQL client tools `pg_dump`, `pg_restore` and `psql`.
Their major version must be the same as or newer than the server's (check with
`SELECT version();`). Commands are shown for Bash; in PowerShell write `$env:DATABASE_URL`
instead of `$DATABASE_URL`.

Backup files contain account data and password hashes. Keep them out of Git: `backups/` and
`*.dump` are listed in `.gitignore`.

## 1. Take a backup

```bash
mkdir -p backups
pg_dump --format=custom --no-owner --no-privileges \
    --file="backups/campus_lending_$(date +%Y%m%d_%H%M).dump" "$DATABASE_URL"
```

`--format=custom` produces one compressed file that `pg_restore` can read. It contains the
schema (tables, constraints, triggers, indexes) and all rows.

## 2. Restore a backup

Restore into an **empty** database. Do not restore over the database you are testing against
unless you intend to replace it.

```bash
# Example target: a new local database
createdb campus_lending_restore
RESTORE_URL="postgresql://postgres:change-me@localhost:5432/campus_lending_restore"

pg_restore --no-owner --no-privileges --exit-on-error \
    --dbname="$RESTORE_URL" backups/campus_lending_YYYYMMDD_HHMM.dump
```

To replace the contents of an existing database instead, add `--clean --if-exists`.

## 3. Verify the restore

Run the same row-count query on the original and on the restored database. The numbers must
match.

```bash
psql -f docs/verify_restore.sql "$DATABASE_URL"
psql -f docs/verify_restore.sql "$RESTORE_URL"
```

Then point the app to the restored database (`DATABASE_URL=$RESTORE_URL`), start it and open
a loan timeline and the notifications page.

## Restore log

The restore must be verified at least once before the final demonstration. Record each check
here.

| Date | Backup file | Source → target | Row counts match | Checked by |
|---|---|---|---|---|
| | | | | |
