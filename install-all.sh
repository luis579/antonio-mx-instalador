#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

# ANTONIO MX - Instalador automatico VLESS XHTTP.
# Compatible con Ubuntu/Debian x86_64.

REPO="luis579/antonio-mx-instalador"
BRANCH="main"
RAW="https://raw.githubusercontent.com/${REPO}/${BRANCH}"
DOMAIN="ionox.antoniomx.blog"
VLESS_PORT=""

RED='\033[1;31m'
GREEN='\033[1;32m'
YELLOW='\033[1;33m'
CYAN='\033[1;36m'
RESET='\033[0m'

ok()   { echo -e "${GREEN}[OK]${RESET} $*"; }
warn() { echo -e "${YELLOW}[AVISO]${RESET} $*"; }
fail() { echo -e "${RED}[ERROR]${RESET} $*" >&2; exit 1; }

[[ "${EUID}" -eq 0 ]] || fail "Ejecuta como root: sudo bash install-all.sh"
[[ "$(uname -m)" == "x86_64" ]] || fail "Arquitectura no compatible: $(uname -m). Se requiere x86_64."

if [[ -r /etc/os-release ]]; then
  . /etc/os-release
  case "${ID:-}" in
    ubuntu|debian) ;;
    *) warn "Distribución no verificada: ${PRETTY_NAME:-desconocida}. Se intentará continuar." ;;
  esac
else
  warn "No se pudo identificar la distribución."
fi

command -v apt-get >/dev/null 2>&1 || fail "Se requiere Ubuntu/Debian con apt-get."
command -v systemctl >/dev/null 2>&1 || fail "Se requiere systemd."

echo ""
read -r -p "Dominio para VLESS XHTTP: " DOMAIN
[[ -n "$DOMAIN" && "$DOMAIN" =~ ^[A-Za-z0-9.-]+$ && "$DOMAIN" != .* && "$DOMAIN" != *. ]] || fail "Dominio no válido."
read -r -p "Puerto TCP [8181]: " VLESS_PORT
VLESS_PORT="${VLESS_PORT:-8181}"
[[ "$VLESS_PORT" =~ ^[0-9]+$ ]] && (( VLESS_PORT >= 1 && VLESS_PORT <= 65535 )) || fail "Puerto TCP no válido."

echo -e "${CYAN}"
echo "======================================================"
echo "             ANTONIO MX - VLESS XHTTP"
echo "                 INSTALADOR AUTOMATICO"
echo "======================================================"
echo -e "${RESET}"
echo "Dominio VLESS : ${DOMAIN}"
echo "Puerto TCP    : ${VLESS_PORT}"
echo "Transporte    : XHTTP"
echo "Seguridad     : none"
echo ""

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y ca-certificates curl iproute2 python3

# No modificar ni detener servicios existentes si el puerto VLESS esta ocupado.
if ss -lntH "sport = :${VLESS_PORT}" 2>/dev/null | grep -q .; then
  ss -lntp "sport = :${VLESS_PORT}" || true
  fail "El puerto TCP ${VLESS_PORT} ya está ocupado. No se modificó ese servicio."
fi

if getent ahostsv4 "$DOMAIN" >/dev/null 2>&1; then
  ok "El dominio ${DOMAIN} resuelve por DNS."
else
  warn "El dominio ${DOMAIN} todavía no resuelve. Configura un registro DNS A hacia la IP pública de esta VPS antes de conectar clientes."
fi

WORK="$(mktemp -d /tmp/antonio-mx-install.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT

echo "Descargando instalar-vless-xhttp.sh..."
curl -fL --retry 3 --connect-timeout 15 "${RAW}/instalar-vless-xhttp.sh" -o "${WORK}/instalar-vless-xhttp.sh"
[[ -s "${WORK}/instalar-vless-xhttp.sh" ]] || fail "La descarga del instalador VLESS está vacía."
chmod 0755 "${WORK}/instalar-vless-xhttp.sh"

echo ""
echo "======================================================"
echo "       INSTALANDO VLESS XHTTP"
echo "======================================================"
echo "Se configurará address y host como ${DOMAIN}."
echo "Se conserva el instalador VLESS original sin modificar."
echo "La configuración usa security=none (sin TLS)."
echo ""

# Se conserva el flujo original de configuración, activación y salida.
printf '1\n%s\n%s\n2\n0\n' "$DOMAIN" "$DOMAIN" | VLESS_PORT="$VLESS_PORT" bash "${WORK}/instalar-vless-xhttp.sh"

systemctl is-active --quiet xray-xhttp.service || fail "VLESS XHTTP no quedó activo. Revisa: journalctl -u xray-xhttp -n 80"
systemctl is-enabled --quiet xray-xhttp.service || warn "El servicio Xray no quedó habilitado al arranque."

# Abrir únicamente el puerto de VLESS en firewalls locales conocidos.
if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q "Status: active"; then
  ufw allow "${VLESS_PORT}/tcp"
  ok "Regla UFW agregada para TCP ${VLESS_PORT}."
elif command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then
  firewall-cmd --permanent --add-port="${VLESS_PORT}/tcp"
  firewall-cmd --reload
  ok "Regla firewalld agregada para TCP ${VLESS_PORT}."
else
  warn "No se detectó UFW/firewalld activo. Si tu proveedor tiene firewall externo, permite TCP ${VLESS_PORT}."
fi

echo ""
echo -e "${GREEN}======================================================"
echo "       INSTALACION VLESS XHTTP COMPLETADA"
echo "======================================================${RESET}"
echo ""
echo "Servicio:"
systemctl --no-pager --full status xray-xhttp.service | sed -n '1,35p' || true
echo ""
echo "Administrador VLESS:"
echo "  vless-xhttp-manager"
echo ""
echo "Logs:"
echo "  journalctl -u xray-xhttp -f"
echo ""
echo "IMPORTANTE:"
echo "  1. Comprueba que ${DOMAIN} tenga un registro DNS A hacia esta VPS."
echo "  2. VLESS usa security=none; esta configuración no tiene TLS."
echo "  3. Crea tus usuarios VLESS con: vless-xhttp-manager"
echo "  4. Permite TCP ${VLESS_PORT} también en el firewall del proveedor."
