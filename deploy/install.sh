#!/usr/bin/env bash
# Puts NexusAI live on a Linux server (Ubuntu or Debian), and updates it when run again.
#   sudo ./deploy/install.sh your-domain.com
#   sudo ./deploy/install.sh                    first run: no domain, uses <server-ip>.sslip.io
#                                               later runs: keeps the address already set
set -euo pipefail
cd "$(dirname "$0")/.."
ENV_FILE=.env.production
say() { printf '\n==> %s\n' "$*"; }
die() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "Run this with sudo."

DOMAIN="${1:-}"
DOMAIN="${DOMAIN#https://}"; DOMAIN="${DOMAIN#http://}"; DOMAIN="${DOMAIN%%/*}"
if [ -z "$DOMAIN" ] && [ -f "$ENV_FILE" ]; then
  DOMAIN=$(sed -n 's/^NEXUS_DOMAIN=//p' "$ENV_FILE")
fi
if [ -z "$DOMAIN" ]; then
  ip=$(curl -4fsS --max-time 10 https://api.ipify.org) || die "Could not find this server's public address. Pass a domain instead."
  DOMAIN="$ip.sslip.io"
fi
[[ "$DOMAIN" =~ ^[A-Za-z0-9.-]+$ ]] || die "'$DOMAIN' is not a domain name."

if ! docker compose version >/dev/null 2>&1; then
  say "Installing Docker"
  curl -fsSL https://get.docker.com -o /tmp/get-docker.sh
  sh /tmp/get-docker.sh
fi

if [ ! -f "$ENV_FILE" ]; then
  say "Creating $ENV_FILE with new passwords"
  secret() { od -An -N"$1" -tx1 /dev/urandom | tr -d ' \n'; }
  ( umask 077; cat > "$ENV_FILE" <<CONF
# Created by deploy/install.sh. Keep a private copy: without NEXUS_SECRET_KEY, saved
# database passwords and AI keys in a backup cannot be read. Never commit this file.
# After changing something here, run: sudo ./deploy/install.sh
NEXUS_DOMAIN=$DOMAIN
NEXUS_SECRET_KEY=$(secret 32)
# Set when the database is first created. Changing them here later does not change the database.
POSTGRES_PASSWORD=$(secret 24)
NEXUS_DEMO_READONLY_PASSWORD=$(secret 24)

# Users must not be able to make this server call addresses inside its own network.
NEXUS_AI_ALLOW_CUSTOM_BASE_URLS=false

# Email (needed for password resets and invitations). To turn it on, fill these in and set smtp.
NEXUS_MAILER=console
NEXUS_SMTP_HOST=
NEXUS_SMTP_PORT=587
NEXUS_SMTP_USER=
NEXUS_SMTP_PASSWORD=
NEXUS_SMTP_FROM="NexusAI <no-reply@$DOMAIN>"

# Optional: one AI key for everybody. You pay for what every user does, and anybody can sign up.
# Left empty, each user adds their own key in Settings.
NEXUS_ANTHROPIC_API_KEY=
NEXUS_OPENAI_API_KEY=

# Optional: web research. Provider is tavily or brave.
NEXUS_SEARCH_PROVIDER=
NEXUS_TAVILY_API_KEY=
NEXUS_BRAVE_API_KEY=
CONF
  )
else
  sed -i "s/^NEXUS_DOMAIN=.*/NEXUS_DOMAIN=$DOMAIN/" "$ENV_FILE"
fi

compose() { docker compose --env-file "$ENV_FILE" -f docker-compose.prod.yml "$@"; }

say "Building (several minutes the first time)"
compose build
say "Starting"
compose up -d --remove-orphans || { compose logs --tail 40 api db; die "The app did not start. The log is above."; }
# These two read files from deploy/, and only a new container sees a file that git pull replaced.
compose up -d --no-deps --force-recreate caddy backup

say "Waiting for https://$DOMAIN"
for _ in $(seq 1 60); do
  if curl -fsS --max-time 5 "https://$DOMAIN/ready" >/dev/null 2>&1; then
    say "NexusAI is live: https://$DOMAIN"
    exit 0
  fi
  sleep 3
done
compose logs --tail 20 caddy
die "The app is running but https://$DOMAIN does not answer yet. Check that the domain points to this server and that ports 80 and 443 are open."
