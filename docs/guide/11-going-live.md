# 11. Going live

How to put NexusAI on the internet, on one Linux server, with HTTPS. One script does the installation and every later update.

## What you need
| | Needed? | Notes |
|---|---|---|
| Linux server | Yes | Ubuntu 24.04 with a public IP address, 2 CPUs, 4 GB of memory and 40 GB of disk. Ports 22, 80 and 443 open |
| Domain name | Recommended | Add an `A` record that points to the server's IP address before installing. Without a domain, the site uses `<server-ip>.sslip.io` |
| SMTP account | Recommended | Without it, password-reset and invitation emails are not sent |
| AI key | Optional | Without a shared key, each user adds their own under Settings → AI keys |

Static hosts such as Vercel or Netlify are not enough: NexusAI also needs a database, an API, a background worker and file storage.

## Install
On the server:
```bash
git clone https://github.com/MukulDhy/NexusAi.git
cd NexusAi
sudo ./deploy/install.sh your-domain.com     # or no name, to use <server-ip>.sslip.io
```
The script installs Docker if it is missing, creates `.env.production` with new random passwords, builds and starts everything, and checks that the site answers over HTTPS. The certificate is obtained and renewed automatically.

Then:
1. Open the site and create your account.
2. Make yourself platform admin: `sudo ./deploy/make-admin.sh you@example.com`
3. Copy `.env.production` to a safe, private place. Without its `NEXUS_SECRET_KEY`, saved database passwords and AI keys cannot be read, even from a backup.

## Change settings
Edit `.env.production` (email, AI keys, web research; every setting is in [chapter 4](04-configuration.md)), then run `sudo ./deploy/install.sh` again. Don't change `NEXUS_SECRET_KEY` or `POSTGRES_PASSWORD` after the first installation.

To send email, set `NEXUS_MAILER=smtp` and fill in the `NEXUS_SMTP_*` values. The mail server must support STARTTLS (normally port 587).

## Update
```bash
git pull
sudo ./deploy/install.sh
```
Database migrations run by themselves. The site is unavailable for a short time while it restarts.

## Backups
Every day the `backup` service writes `nexus-<time>.dump` (database) and `files-<time>.tar.gz` (uploaded files) to `backups/` and keeps 7 days. They are on the same server, so copy them somewhere else regularly.

The commands below use this shortcut:
```bash
alias nexus='sudo docker compose --env-file .env.production -f docker-compose.prod.yml'
```
Back up now:
```bash
nexus exec backup bash /backup.sh
```
Restore (this **replaces** the current data and files). Use the two files with the same time:
```bash
nexus stop api worker
nexus exec -T db pg_restore -U nexus -d nexus --clean --if-exists --single-transaction < backups/nexus-<time>.dump
nexus run --rm --no-deps -T --user root --entrypoint sh api -c 'find /app/storage -mindepth 1 -delete; tar -xz -C /app/storage' < backups/files-<time>.tar.gz
sudo ./deploy/install.sh
```

## Before you share the address
- **Anybody can sign up.** There is no switch that closes registration. If you set a shared AI key, every user spends your money, so set a spending limit with the AI provider.
- Only ports 80 and 443 are published. The database and API are not reachable from the internet.
- The app can connect to databases that the server can reach. Don't run it on a server inside a private network with other databases.

## If something is wrong
| Problem | Check |
|---|---|
| The site does not open | The domain points to the server, and ports 80 and 443 are open in the hosting provider's firewall |
| Certificate errors | `nexus logs caddy` |
| "502" or the app doesn't start | `nexus ps`, then `nexus logs api` |
| Emails don't arrive | `nexus logs worker`, and Monitoring → Health in the app |
| The build is killed | The server has too little memory. Use 4 GB |
