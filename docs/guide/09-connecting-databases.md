# 9. Connecting databases

This chapter shows how to connect every supported database, whether it runs on your own machine, on a company server or in the cloud. For the settings reference see [04-configuration.md](04-configuration.md).

## What you can connect
| Type | Versions and flavors | Query language | You choose |
|---|---|---|---|
| PostgreSQL | Local, server, and hosted services that speak PostgreSQL | SQL | Schemas |
| MySQL / MariaDB | Local, server, and hosted services that speak MySQL or MariaDB | SQL | Databases |
| Microsoft SQL Server | Local, server, and hosted services that speak T-SQL | T-SQL | Schemas |
| MongoDB | Local, server, and Atlas (`mongodb+srv`) | Aggregation pipelines | Databases |

NexusAI connects over the network with the details you enter. It has no connection-string box yet: you fill in the fields below (host, port, user and so on) instead of pasting a URL.

## The five-minute path
1. Create a **read-only** login on your database (see [Create a read-only user](#create-a-read-only-user)).
2. Make sure the NexusAI **server** can reach the database (see [Network access](#network-access)).
3. In NexusAI open **Sources → Add source**, pick the type and fill in the details.
4. Press **Test connection**. A green result means the login works.
5. Press **Next**, tick the schemas or databases the AI may use, and save.

## Fields by database type
| Field | PostgreSQL | MySQL / MariaDB | SQL Server | MongoDB |
|---|---|---|---|---|
| Host | yes | yes | yes | yes (no `mongodb://` prefix, no port for SRV) |
| Port | 5432 | 3306 | 1433 | 27017 (ignored for SRV) |
| Database | yes | yes (the form requires one; you can include more databases in the next step) | yes | optional ("Default database") |
| Username / password | yes | yes | yes | optional, but needed for any database with authentication |
| Encryption option | SSL mode | Use TLS | Trust server certificate | Use TLS (always on for SRV) |
| Other | | | | Auth database (default `admin`), **Atlas / SRV connection** toggle |

The default port fills in when you pick the type.

### SSL mode (PostgreSQL)
| Value | Use when |
|---|---|
| `disable` | Local development only |
| `prefer` | Default. Encrypts when the server supports it. |
| `require` | Hosted databases that demand encryption |
| `verify-ca` / `verify-full` | You want the server's certificate checked (use for production over the internet) |

### Use TLS (MySQL, MongoDB)
Turn it on for any database reached over the internet. Most hosted MySQL and all Atlas clusters require it. MongoDB with the SRV toggle always uses TLS.

### Trust server certificate (SQL Server)
Turn it on when the server uses a self-signed certificate (common for local, Docker and some hosted instances). Leave it off if the server has a certificate from a trusted authority.

## Connection string cheat sheet
NexusAI has no box for a connection string. Each part of a URL goes into its own field of the form (**Sources → Add source**). The URLs below are examples with made-up names, shown only to explain where each part goes. Replace them with your own values.

General shape: `scheme://USER:PASSWORD@HOST:PORT/DATABASE?options`

### PostgreSQL
Example: `postgresql://nexus_ro:s3cret@db.example.com:5432/shop?sslmode=require`

| Part of the URL | Form field | Value |
|---|---|---|
| `nexus_ro` | Username | `nexus_ro` |
| `s3cret` | Password | `s3cret` (type it as-is, do not URL-encode) |
| `db.example.com` | Host | `db.example.com` |
| `5432` | Port | `5432` (filled in automatically) |
| `shop` | Database | `shop` |
| `sslmode=require` | SSL mode | `require` (the list has `disable`, `prefer`, `require`, `verify-ca`, `verify-full`) |

Then choose the **schemas** in the next step (for example `public`).

### MySQL / MariaDB
Example: `mysql://nexus_ro:s3cret@mysql.example.com:3306/shop`

| Part of the URL | Form field | Value |
|---|---|---|
| `nexus_ro` / `s3cret` | Username / Password | as written |
| `mysql.example.com` | Host | `mysql.example.com` |
| `3306` | Port | `3306` |
| `shop` | Database | `shop` |
| (`ssl-mode=REQUIRED` or similar option) | Use TLS | On for anything reached over the internet |

Then choose the **databases** in the next step. In MySQL a database is what other systems call a schema.

### SQL Server
Example: `sqlserver://nexus_ro:Str0ng!pass@sql.example.com:1433;database=shop;encrypt=true`

| Part | Form field | Value |
|---|---|---|
| `nexus_ro` / `Str0ng!pass` | Username / Password | as written |
| `sql.example.com` | Host | `sql.example.com` |
| `1433` | Port | `1433` |
| `database=shop` | Database | `shop` |
| `TrustServerCertificate=true` (if your string has it) | Trust server certificate | On only for a self-signed certificate |

Then choose the **schemas** (for example `dbo`). For Azure-style hosts the username can need the `user@server` form.

### MongoDB (local or self-hosted, no SRV)
Example: `mongodb://nexus_ro:s3cret@localhost:27017/shop?authSource=admin`

| Part of the URL | Form field | Value |
|---|---|---|
| `nexus_ro` / `s3cret` | Username / Password | as written |
| `localhost` | Host | `localhost` (no `mongodb://` prefix) |
| `27017` | Port | `27017` |
| `shop` | Default database | `shop` (optional) |
| `authSource=admin` | Auth database | `admin`, or the database where the user was created |
| `tls=true` | Use TLS | On if the server requires it |
| | Atlas / SRV connection | Off |

### MongoDB Atlas (`mongodb+srv`)
Example: `mongodb+srv://nexus_ro:s3cret@cluster0.ab1cd.mongodb.net/shop?retryWrites=true`

| Part of the URL | Form field | Value |
|---|---|---|
| `mongodb+srv://` | Atlas / SRV connection | **On**. The field then reads "Cluster host (SRV)", the port is ignored and TLS is always used |
| `cluster0.ab1cd.mongodb.net` | Cluster host (SRV) | exactly the host, without `mongodb+srv://` or a path |
| `nexus_ro` / `s3cret` | Username / Password | as written |
| `shop` | Default database | `shop` (optional) |
| (not in the string) | Auth database | `admin` |
| `retryWrites=true` and similar options | | Not needed. Leave them out |

Also allow the NexusAI server's IP address under **Network Access** in Atlas.

### Generic hosted examples
These show the pattern that managed services use. The host names are invented. They are examples, not tested connections: NexusAI has been tested only against local Docker databases (see [Cloud SQL, RDS, Azure SQL and similar](#cloud-sql-rds-azure-sql-and-similar)).

| What your provider shows | Type | Host | Port | Other fields |
|---|---|---|---|---|
| `postgresql://app:pw@mydb.abc123.region.example-cloud.com:5432/postgres` | PostgreSQL | `mydb.abc123.region.example-cloud.com` | 5432 | SSL mode `require` |
| `mysql://app:pw@mysql-1.example-cloud.com:3306/app` | MySQL / MariaDB | `mysql-1.example-cloud.com` | 3306 | Use TLS on |
| `Server=tcp:sqlsrv.example-cloud.net,1433;Database=app;User ID=app;Password=pw;Encrypt=True` | SQL Server | `sqlsrv.example-cloud.net` | 1433 | Database `app`. Trust server certificate off unless self-signed |
| `mongodb+srv://app:pw@cluster1.xyz12.example-cloud.com/app` | MongoDB | `cluster1.xyz12.example-cloud.com` | (ignored) | Atlas / SRV connection on, auth database `admin` |

Special characters in a password go into the Password field as they are. If the provider's string shows `%40` for `@` or `%23` for `#`, type `@` or `#` in NexusAI.

## Local databases
Use `localhost` as the host when the database runs on the same machine as the NexusAI **API server**.

- If NexusAI itself runs **in Docker** and the database runs on your computer, `localhost` points at the container, not at your computer. Use `host.docker.internal` (Docker Desktop) as the host instead.
- If both run in the same Docker Compose project, use the service name as the host.

| Example | Host | Port | Notes |
|---|---|---|---|
| Local PostgreSQL | `localhost` | 5432 | SSL mode `prefer` or `disable` |
| Local MySQL | `localhost` | 3306 | TLS off |
| Local SQL Server | `localhost` | 1433 | Turn on Trust server certificate |
| Local MongoDB | `localhost` | 27017 | Auth database is where the user was created, often `admin` |

The bundled demo database is PostgreSQL on `localhost:55432`, database `nexus_demo`, user `nexus_readonly`.

## Online and cloud databases
The same fields apply. Use the host name your provider gives you.

### Typical steps for any hosted database
1. Copy the host name, port, database, user and password from the provider's dashboard or connection page.
2. If you only have a connection string such as `postgresql://user:pass@host:5432/db`, read it as `scheme://USER:PASSWORD@HOST:PORT/DATABASE` and type each part into its own field.
3. Turn encryption on (SSL mode `require`, or Use TLS).
4. Allow the NexusAI server's IP address in the provider's firewall or network access list.
5. Test the connection.

If the password contains special characters, type it as-is in the password field. Do not URL-encode it.

### MongoDB Atlas (`mongodb+srv`)
Atlas gives you a string like `mongodb+srv://myuser:mypass@cluster0.ab1cd.mongodb.net/mydb`. Enter it like this:

| Field | Value from the example |
|---|---|
| Cluster host (SRV) | `cluster0.ab1cd.mongodb.net` |
| Atlas / SRV connection | On |
| Username | `myuser` |
| Password | `mypass` |
| Default database | `mydb` (or leave empty and choose databases in the next step) |
| Auth database | `admin` |

Also add the NexusAI server's IP under Atlas **Network Access** and give the user at least the `read` role.

### Other MongoDB hosts without SRV
Enter the host name and port (usually 27017), turn **Use TLS** on if the provider requires it, and set the auth database the user was created in.

### Cloud SQL, RDS, Azure SQL and similar
Pick the engine type (PostgreSQL, MySQL or SQL Server), use the endpoint host name from the provider, and turn on encryption. These providers usually require you to add the server's IP address to an allow-list, and for Azure SQL the login name may need the `user@server` form. Check your provider's connection page.

NexusAI has been tested against local Docker databases for every type. It has not been tested against specific hosted services, so a provider with unusual requirements may need a different setting.

## Create a read-only user
NexusAI only reads, and enforces that itself, but a read-only login is the safest setup. Replace names and passwords.

**PostgreSQL**
```sql
CREATE ROLE nexus_ro LOGIN PASSWORD 'change-me';
GRANT CONNECT ON DATABASE mydb TO nexus_ro;
GRANT USAGE ON SCHEMA public TO nexus_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO nexus_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO nexus_ro;
```

**MySQL / MariaDB**
```sql
CREATE USER 'nexus_ro'@'%' IDENTIFIED BY 'change-me';
GRANT SELECT ON mydb.* TO 'nexus_ro'@'%';
```
Use a narrower host than `%` if you can.

**SQL Server**
```sql
CREATE LOGIN nexus_ro WITH PASSWORD = 'Change-me-123!';
USE mydb;
CREATE USER nexus_ro FOR LOGIN nexus_ro;
ALTER ROLE db_datareader ADD MEMBER nexus_ro;
```
SQL Server has no read-only transaction mode, so a `db_datareader`-only login matters more here. NexusAI warns you if the login can modify data.

**MongoDB**
```js
use admin
db.createUser({ user: "nexus_ro", pwd: "change-me", roles: [{ role: "read", db: "mydb" }] })
```
On Atlas, create the user under **Database Access** with the built-in `read` role.

## Network access
The connection is made from the **NexusAI API server**, not from your browser. So:
- The database must accept connections from the server's IP address.
- Firewalls, security groups and cloud allow-lists must include that address.
- For a database on a private network, run NexusAI inside the same network or use a VPN or tunnel.
- The database must listen on a network address, not only on its own machine (PostgreSQL `listen_addresses`, MySQL `bind-address`).

## Choosing what the AI can see
After the test passes, the next step lists every schema (PostgreSQL, SQL Server) or database (MySQL, MongoDB) your login can see. Tick the ones to include. Only those are read, shown to the AI and queryable. You can change the choice later under **Source → Access**, where you can also limit by role and allow-list tables and columns.

## Editing a connection
Open the source and change the details. Leave the password empty to keep the stored one. Replacing it stores the new password encrypted.

## Troubleshooting
| Message or symptom | Likely cause and fix |
|---|---|
| "Authentication failed: check the username and password" | The database rejected the login. Re-type the password (browsers may autofill the wrong one). For MySQL check the user's allowed host. For PostgreSQL check `pg_hba.conf`. For MongoDB check the auth database. |
| Timeout, "could not connect", "connection refused" | The server can't reach the database. Check the host, port, firewall and allow-list, and that the database is running. In Docker, `localhost` is the container. |
| SSL or certificate errors | Match encryption to what the server expects: SSL mode, Use TLS, or Trust server certificate. |
| "No schemas found" or an empty list | The login can't see any. Grant it access, or check the database name. |
| Atlas connection fails | SRV is off, the IP isn't in Network Access, or the auth database is not `admin`. |
| Tables you expect are missing | Their schema or database wasn't ticked, or a table allow-list excludes them. |
| Connection works in a database tool but not here | The tool runs on your computer and NexusAI runs on a server. The server needs access too. |
| Free plan limit | The Free plan allows 10 connections. Delete an unused one, or upgrade under Billing. |

Error messages never include your password.

## Questions the AI can answer once connected
- SQL sources: "Show monthly revenue by category for 2026 and flag any drop."
- MongoDB: "How many orders per status this quarter?" The AI writes an aggregation pipeline over one collection and shows it to you.
