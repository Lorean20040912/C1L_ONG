#!/usr/bin/env bash
# Instalarea ContaHub pe un server Linux, dintr-o singură comandă (din dosarul aplicației):
#   sudo bash deploy/install.sh
# Creează .env cu chei aleatorii (doar dacă nu există), pornește aplicația și creează primul utilizator.
# Rularea din nou nu schimbă cheile: doar actualizează și repornește.
set -euo pipefail
cd "$(dirname "$0")/.."

say() { printf '\n== %s\n' "$*"; }
ask() { local v; read -r -p "$1 " v; printf '%s' "$v"; }
key() { openssl rand -hex 32; }

if ! command -v docker >/dev/null 2>&1; then
  say "Docker nu e instalat"
  [ "$(ask 'Îl instalez acum? [d/n]')" = "d" ] || exit 1
  curl -fsSL https://get.docker.com | sh
fi
command -v openssl >/dev/null 2>&1 || { echo "Lipsește openssl (apt install openssl)"; exit 1; }

if [ -f .env ]; then
  say ".env există — cheile rămân aceleași"
else
  say "Configurarea"
  echo "1) server cu domeniu, HTTPS automat (acces de oriunde)"
  echo "2) calculator în rețeaua biroului, fără domeniu (doar în rețeaua internă)"
  mode=$(ask "Alegeți 1 sau 2:")
  if [ "$mode" = "1" ]; then
    domain=$(ask "Domeniul (de ex. contahub.firma.md):")
    [ -n "$domain" ] || { echo "Domeniul e obligatoriu"; exit 1; }
    url="https://$domain"
    port="127.0.0.1:8080"
  else
    ip=$(hostname -I 2>/dev/null | awk '{print $1}')
    ip=${ip:-localhost}
    domain=""
    url="http://$ip:8080"
    port="8080"
  fi
  umask 077
  cat > .env <<EOF
# generat de deploy/install.sh — păstrați o copie în loc sigur; cheile nu se mai schimbă
DOMAIN=$domain
APP_BASE_URL=$url
CORS_ORIGINS=$url
HTTP_PORT=$port
POSTGRES_PASSWORD=$(key)
APP_DB_PASSWORD=$(key)
JWT_SECRET=$(key)
ENCRYPTION_KEY=$(key)
PERSONAL_DATA_KEY=$(openssl rand -base64 32 | tr '+/' '-_')
DEMO_EMAIL=
DEMO_PASSWORD=
BACKUP_DAYS=30
EOF
  echo "Scris .env ($url)"
fi

domain=$(grep -E '^DOMAIN=' .env | cut -d= -f2- || true)
files=(-f docker-compose.yml)
[ -n "$domain" ] && files+=(-f docker-compose.prod.yml)

say "Pornirea (prima dată durează câteva minute)"
docker compose "${files[@]}" up -d --build

say "Așteptarea aplicației"
for _ in $(seq 1 60); do
  if docker compose "${files[@]}" exec -T api python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')" >/dev/null 2>&1; then
    ok=1; break
  fi
  sleep 5
done
[ "${ok:-}" = "1" ] || { echo "Aplicația nu răspunde; vedeți: docker compose logs api"; exit 1; }

if [ "$(ask 'Creez un utilizator administrator acum? [d/n]')" = "d" ]; then
  email=$(ask "E-mail:")
  name=$(ask "Numele și prenumele:")
  docker compose "${files[@]}" exec api python -m app.create_user --email "$email" --name "$name"
fi

url=$(grep -E '^APP_BASE_URL=' .env | cut -d= -f2-)
say "Gata: $url"
echo "Utilizatorii noi se adaugă din aplicație: Administrare → Utilizatori și drepturi."
