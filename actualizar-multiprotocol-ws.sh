#!/usr/bin/env bash
# Actualización conservadora del módulo WS para instalaciones existentes.
# No instala Xray ni modifica config.json / xray-xhttp.service.
set -Eeuo pipefail
umask 077

REPO="luis579/antonio-mx-instalador"
MODULE_COMMIT="6c0fbe2cf4d015b61e3656696286457e348e0bcf"
MODULE_URL="https://raw.githubusercontent.com/${REPO}/${MODULE_COMMIT}/multiprotocol-ws-manager.py"
INSTALLER_COMMIT="d7a1ba001acc7acd4ca7b80ace23c1be0e2c581d"
INSTALLER_URL="https://raw.githubusercontent.com/${REPO}/${INSTALLER_COMMIT}/instalar-vless-xhttp.sh"
BASE="/etc/xray-vless-xhttp"
STATE="${BASE}/manager.json"
XHTTP_CONFIG="${BASE}/config.json"
XHTTP_UNIT="/etc/systemd/system/xray-xhttp.service"
MODULE="/usr/local/bin/vless-ws-manager"
APP="/usr/local/bin/vless-xhttp-manager"
WS_CONFIG="${BASE}/ws-config.json"
WS_UNIT="/etc/systemd/system/xray-ws.service"
SYNC_UNIT="/etc/systemd/system/vless-ws-sync.service"
SYNC_TIMER="/etc/systemd/system/vless-ws-sync.timer"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP="/var/backups/antonio-mx-ws-update/${STAMP}"
TMP="$(mktemp -d)"
SUCCESS=0
TIMER_WAS_ACTIVE=0
XHTTP_WAS_ACTIVE=0

cleanup(){ rm -rf "$TMP"; }
rollback(){
  local rc=$?
  if (( SUCCESS == 0 )); then
    echo "ERROR: actualización incompleta; restaurando los archivos anteriores..."
    systemctl disable --now vless-ws-sync.timer >/dev/null 2>&1 || true
    for pair in "manager:$APP" "module:$MODULE" "state:$STATE" "wsconfig:$WS_CONFIG" "wsunit:$WS_UNIT" "syncunit:$SYNC_UNIT" "synctimer:$SYNC_TIMER"; do
      key="${pair%%:*}"; path="${pair#*:}"
      if [[ -f "$BACKUP/${key}.present" ]]; then
        install -D -m "$(cat "$BACKUP/${key}.mode")" "$BACKUP/${key}.backup" "$path"
      else
        rm -f "$path"
      fi
    done
    systemctl daemon-reload >/dev/null 2>&1 || true
    if (( TIMER_WAS_ACTIVE )); then systemctl enable --now vless-ws-sync.timer >/dev/null 2>&1 || true; fi
    if (( XHTTP_WAS_ACTIVE )); then
      systemctl is-active --quiet xray-xhttp.service || echo "AVISO: el estado activo de XHTTP cambió; no se reinició para evitar alterar su sesión."
    fi
  fi
  cleanup
  return "$rc"
}
trap rollback EXIT

[[ "$EUID" -eq 0 ]] || { echo "Ejecuta como root."; exit 1; }
for cmd in curl python3 systemctl sha256sum install; do command -v "$cmd" >/dev/null || { echo "Falta dependencia: $cmd"; exit 1; }; done
[[ -d "$BASE" && -s "$STATE" && -s "$XHTTP_CONFIG" && -s "$XHTTP_UNIT" ]] || {
  echo "No se reconoce una instalación existente completa de VLESS XHTTP. No se modificó nada."; exit 1;
}
[[ -x /usr/local/bin/xray ]] || { echo "No se encontró /usr/local/bin/xray. No se modificó nada."; exit 1; }

python3 - "$STATE" "$XHTTP_CONFIG" <<'PY'
import json,sys
for path in sys.argv[1:]:
    with open(path, encoding="utf-8") as f: obj=json.load(f)
    if path.endswith("manager.json") and not isinstance(obj.get("users"),list):
        raise SystemExit("manager.json no contiene users como lista")
    if path.endswith("config.json") and not isinstance(obj,dict):
        raise SystemExit("config.json XHTTP no es un objeto JSON")
PY

XHTTP_HASH="$(sha256sum "$XHTTP_CONFIG" | awk '{print $1}')"
XHTTP_WAS_ACTIVE=0
systemctl is-active --quiet xray-xhttp.service && XHTTP_WAS_ACTIVE=1 || true
TIMER_WAS_ACTIVE=0
systemctl is-active --quiet vless-ws-sync.timer && TIMER_WAS_ACTIVE=1 || true

install -d -m 0700 "$BACKUP"
save_file(){
  local key="$1" path="$2"
  if [[ -e "$path" ]]; then
    touch "$BACKUP/${key}.present"
    stat -c '%a' "$path" > "$BACKUP/${key}.mode"
    cp -a "$path" "$BACKUP/${key}.backup"
  fi
}
save_file manager "$APP"
save_file module "$MODULE"
save_file state "$STATE"
save_file wsconfig "$WS_CONFIG"
save_file wsunit "$WS_UNIT"
save_file syncunit "$SYNC_UNIT"
save_file synctimer "$SYNC_TIMER"

echo "Descargando administrador integrado desde commit fijo: $INSTALLER_COMMIT"
curl --fail --silent --show-error --location "$INSTALLER_URL" -o "$TMP/installer.sh"
python3 - "$TMP/installer.sh" "$TMP/vless-xhttp-manager.py" <<'PY'
import sys
source, target = sys.argv[1:]
inside = False
found = False
with open(source, encoding="utf-8") as src, open(target, "w", encoding="utf-8") as dst:
    for line in src:
        if line.rstrip("\\n") == 'cat > "$APP" <<\'PYTHON\'':
            inside = True
            found = True
            continue
        if inside and line.rstrip("\\n") == "PYTHON":
            break
        if inside:
            dst.write(line)
if not found:
    raise SystemExit("No se encontró el código del administrador dentro del instalador.")
PY
python3 -m py_compile "$TMP/vless-xhttp-manager.py"
grep -q 'def ws_admin_menu' "$TMP/vless-xhttp-manager.py"
grep -q 'configure-protocol' "$TMP/vless-xhttp-manager.py"

echo "Descargando módulo WS desde commit fijo: $MODULE_COMMIT"
curl --fail --silent --show-error --location "$MODULE_URL" -o "$TMP/vless-ws-manager.py"
python3 -m py_compile "$TMP/vless-ws-manager.py"
grep -q 'def sync' "$TMP/vless-ws-manager.py"
grep -q 'xray-ws.service' "$TMP/vless-ws-manager.py"

install -o root -g root -m 0700 "$TMP/vless-xhttp-manager.py" "$APP"
install -o root -g root -m 0700 "$TMP/vless-ws-manager.py" "$TMP/vless-ws-manager"
install -o root -g root -m 0700 "$TMP/vless-ws-manager" "$MODULE"
python3 -m py_compile "$APP" "$MODULE"

cat > "$SYNC_UNIT" <<EOF
[Unit]
Description=Synchronize independent VLESS VMess Trojan WS users
After=network-online.target
Wants=network-online.target
ConditionPathExists=$STATE

[Service]
Type=oneshot
User=root
Group=root
ExecStart=$MODULE sync
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=true
EOF
chmod 0644 "$SYNC_UNIT"

cat > "$SYNC_TIMER" <<'EOF'
[Unit]
Description=Periodic synchronization for Antonio MX WS protocols

[Timer]
OnBootSec=2min
OnUnitActiveSec=2min
RandomizedDelaySec=20
Persistent=true
Unit=vless-ws-sync.service

[Install]
WantedBy=timers.target
EOF
chmod 0644 "$SYNC_TIMER"

echo "Validando y aplicando solo la configuración WS..."
"$MODULE" sync
systemctl daemon-reload
systemctl enable --now vless-ws-sync.timer
systemctl start vless-ws-sync.service

[[ "$(sha256sum "$XHTTP_CONFIG" | awk '{print $1}')" == "$XHTTP_HASH" ]] || {
  echo "ERROR: config.json XHTTP cambió inesperadamente."; exit 1;
}
if (( XHTTP_WAS_ACTIVE )); then
  systemctl is-active --quiet xray-xhttp.service || {
    echo "ERROR: XHTTP dejó de estar activo. No se reinició automáticamente."; exit 1;
  }
fi

SUCCESS=1
echo "Actualización del administrador unificado XHTTP + WS completada."
echo "Menú WS integrado: VLESS WS, VMess WS y Trojan WS."
echo "Cada protocolo permite puerto automático (Enter) o puerto manual."
echo "TLS sigue siendo opcional y compartido; por defecto las instalaciones nuevas usan SIN TLS."
echo "Backup: $BACKUP"
echo "XHTTP: config.json sin cambios (SHA256 verificado); servicio no reiniciado."
echo "Sincronización WS: timer cada 2 minutos."
echo "No se activó ningún protocolo WS que estuviera deshabilitado."
trap - EXIT
cleanup
