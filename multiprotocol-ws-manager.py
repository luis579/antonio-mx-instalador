#!/usr/bin/env python3
"""Aislador WS para VLESS XHTTP Manager. XHTTP nunca se edita desde este módulo."""
import base64, json, os, shutil, socket, subprocess, sys, time, urllib.parse
from pathlib import Path

BASE = Path("/etc/xray-vless-xhttp")
STATE = BASE / "manager.json"
XRAY = Path("/usr/local/bin/xray")
CONFIG = BASE / "ws-config.json"
UNIT = Path("/etc/systemd/system/xray-ws.service")
SERVICE = "xray-ws"
DEFAULT_PATH = "/ws"

def load():
    data = json.loads(STATE.read_text())
    if not isinstance(data.get("users"), list):
        raise ValueError("Lista de usuarios inválida")
    data.setdefault("ws", {"enabled": {}, "ports": {}, "tls": False, "path": DEFAULT_PATH})
    data["ws"].setdefault("enabled", {})
    data["ws"].setdefault("ports", {})
    data["ws"].setdefault("tls", False)
    data["ws"].setdefault("path", DEFAULT_PATH)
    return data

def save(data):
    tmp = STATE.with_suffix(".ws.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    os.chmod(tmp, 0o600)
    tmp.replace(STATE)
    os.chmod(STATE, 0o600)

def active_users(data):
    now = int(time.time())
    active = []
    for user in data["users"]:
        expiration = user.get("expires_at")
        if expiration is None:
            active.append(user)
            continue
        try:
            if int(expiration) > now:
                active.append(user)
        except (TypeError, ValueError):
            # Igual que el gestor XHTTP: una fecha dañada no elimina usuarios.
            active.append(user)
    return active

def ask(prompt, default=""):
    value = input(f"{prompt}" + (f" [{default}]" if default else "") + ": ").strip()
    return value or default

def validate_domain(domain):
    if not domain or "/" in domain or ":" in domain or " " in domain:
        raise ValueError("Dominio no válido")
    try:
        socket.getaddrinfo(domain, 80, type=socket.SOCK_STREAM)
    except OSError:
        raise ValueError("El dominio no resuelve por DNS")
    return domain

def obtain_certificate(domain):
    validate_domain(domain)
    if shutil.which("certbot") is None:
        subprocess.run(["apt-get", "update"], check=True)
        subprocess.run(["apt-get", "install", "-y", "certbot"], check=True)
    # HTTP-01 standalone requiere el puerto 80 disponible; no se detienen servicios automáticamente.
    check = subprocess.run(["bash", "-lc", "ss -lntH '( sport = :80 )'"], text=True, capture_output=True)
    if check.stdout.strip():
        raise RuntimeError("Puerto 80 ocupado. Libéralo o configura manualmente Certbot webroot; no detendré Nginx/otros servicios.")
    subprocess.run(["certbot", "certonly", "--standalone", "--preferred-challenges", "http",
                    "-d", domain, "--register-unsafely-without-email", "--agree-tos",
                    "--non-interactive"], check=True)
    cert = Path(f"/etc/letsencrypt/live/{domain}/fullchain.pem")
    key = Path(f"/etc/letsencrypt/live/{domain}/privkey.pem")
    if not cert.is_file() or not key.is_file():
        raise RuntimeError("Certificado/clave no encontrados")
    subprocess.run(["openssl", "x509", "-in", str(cert), "-noout", "-checkhost", domain], check=True)
    subprocess.run(["openssl", "x509", "-in", str(cert), "-noout", "-checkend", "86400"], check=True)
    cert_pub = subprocess.check_output(["openssl", "x509", "-in", str(cert), "-pubkey", "-noout"])
    key_pub = subprocess.check_output(["openssl", "pkey", "-in", str(key), "-pubout"])
    if cert_pub.strip() != key_pub.strip():
        raise RuntimeError("La clave privada no corresponde al certificado")
    hook_dir = Path("/etc/letsencrypt/renewal-hooks/deploy")
    hook_dir.mkdir(parents=True, exist_ok=True)
    hook = hook_dir / "antonio-mx-xray-ws-reload"
    hook.write_text(
        "#!/bin/sh\n"
        + f'if [ "$RENEWED_LINEAGE" = "/etc/letsencrypt/live/{domain}" ]; then\n'
        + "  systemctl restart xray-ws.service\n"
        + "fi\n"
    )
    os.chmod(hook, 0o700)
    subprocess.run(["systemctl", "enable", "--now", "certbot.timer"], check=False)
    return str(cert), str(key)

def configure_protocol(data, proto):
    if proto not in ("vless", "vmess", "trojan"):
        raise ValueError("Protocolo no válido")
    ws = data["ws"]
    previous_ws = json.loads(json.dumps(ws))
    defaults = {"vless": 8080, "vmess": 8081, "trojan": 8082}
    print(f"\\nConfiguración independiente: {proto.upper()} WS")
    current = int(ws["ports"].get(proto, defaults[proto]))
    raw_port = ask(f"Puerto TCP para {proto.upper()} (Enter = automático)", "")
    if not raw_port or raw_port.lower() in ("auto", "0"):
        candidates = []
        for candidate in (current, defaults[proto], 443, 8443, 2053, 2083, 2087, 2096, 8080, 8081, 8082, 8880, 8888):
            if candidate not in candidates:
                candidates.append(candidate)
        used_by_ws = {int(v) for k, v in ws["ports"].items()
                      if k != proto and ws["enabled"].get(k)}
        port = None
        for candidate in candidates:
            if candidate == 8181 or candidate in used_by_ws:
                continue
            probe = subprocess.run(
                ["bash", "-lc", f"ss -lntH '( sport = :{candidate} )'"],
                text=True, capture_output=True
            )
            # Conserva el puerto actual aunque ya esté escuchando por xray-ws.
            if not probe.stdout.strip() or (ws["enabled"].get(proto) and candidate == current):
                port = candidate
                break
        if port is None:
            raise RuntimeError("No se encontró un puerto TCP libre. Introduce uno manualmente.")
    else:
        try:
            port = int(raw_port)
        except ValueError:
            raise ValueError("Puerto no válido.")
        if not 1 <= port <= 65535 or port == 8181:
            raise ValueError("Puerto inválido o reservado para XHTTP.")
        if port in [int(v) for k, v in ws["ports"].items()
                    if k != proto and ws["enabled"].get(k)]:
            raise ValueError("Ese puerto ya está asignado a otro protocolo WS.")
    ws["ports"][proto] = port
    ws["enabled"][proto] = True
    save(data)
    try:
        sync(data)
    except Exception:
        data["ws"] = previous_ws
        save(data)
        try:
            sync(data)
        except Exception:
            pass
        raise
    print(f"{proto.upper()} WS quedó habilitado en TCP {port}.")
    print("Los demás protocolos conservan su estado y sus puertos.")


def disable_protocol(data, proto):
    if proto not in ("vless", "vmess", "trojan"):
        raise ValueError("Protocolo no válido")
    ws = data["ws"]
    previous_ws = json.loads(json.dumps(ws))
    if not ws["enabled"].get(proto):
        print(f"{proto.upper()} WS ya está deshabilitado.")
        return
    confirm = ask(f"Escribe SI para desactivar únicamente {proto.upper()} WS", "NO")
    if confirm != "SI":
        print("Operación cancelada.")
        return
    ws["enabled"][proto] = False
    save(data)
    try:
        sync(data)
    except Exception:
        data["ws"] = previous_ws
        save(data)
        try:
            sync(data)
        except Exception:
            pass
        raise
    print(f"{proto.upper()} WS desactivado. Los otros protocolos no se modificaron.")


def configure_tls(data):
    ws = data["ws"]
    previous_ws = json.loads(json.dumps(ws))
    enabled = ask("Activar TLS compartido para los protocolos WS habilitados? (s/n)",
                  "s" if ws.get("tls") else "n").lower() in ("s", "si", "sí", "y")
    if enabled:
        domain = ask("Dominio DNS apuntando a esta VPS",
                     ws.get("domain", data.get("host", data.get("address", ""))))
        cert, key = obtain_certificate(domain)
        ws["domain"], ws["cert"], ws["key"] = domain, cert, key
        ws["tls"] = True
    else:
        if any(ws["enabled"].get(p) for p in ("vless", "vmess", "trojan")):
            confirm = ask("Esto quitará TLS de TODOS los WS activos. Escribe SI para confirmar", "NO")
            if confirm != "SI":
                print("Se conserva la configuración TLS actual.")
                return
        ws["tls"] = False
    save(data)
    try:
        sync(data)
    except Exception:
        data["ws"] = previous_ws
        save(data)
        try:
            sync(data)
        except Exception:
            pass
        raise
    print("TLS compartido actualizado para los protocolos WS activos.")


def configure(data):
    print("\\nConfiguración individual de protocolos WS")
    for proto in ("vless", "vmess", "trojan"):
        state = "ACTIVO" if data["ws"]["enabled"].get(proto) else "DESACTIVADO"
        print(f"  {proto.upper()}: {state}")
    print("Usa el menú individual para activar o desactivar cada protocolo.")

def build(data):
    ws = data["ws"]
    users = active_users(data)
    path = ws.get("path", DEFAULT_PATH)
    inbounds = []
    for proto in ("vless", "vmess", "trojan"):
        if not ws["enabled"].get(proto):
            continue
        port = int(ws["ports"][proto])
        ss = {"network":"ws","security":"tls" if ws.get("tls") else "none",
              "wsSettings":{"path":path,"headers":{"Host":ws.get("domain", data.get("host", data["address"]))}}}
        if ws.get("tls"):
            ss["tlsSettings"] = {"alpn":["http/1.1"],"certificates":[{"certificateFile":ws["cert"],"keyFile":ws["key"]}]}
        if proto == "vless":
            settings = {"clients":[{"id":u["uuid"],"email":u["name"]} for u in users],"decryption":"none"}
        elif proto == "vmess":
            settings = {"clients":[{"id":u["uuid"],"alterId":0,"email":u["name"]} for u in users]}
        else:
            settings = {"clients":[{"password":u["uuid"],"email":u["name"]} for u in users]}
        inbound = {"tag":f"{proto}-ws-in","listen":"0.0.0.0","port":port,"protocol":proto,
                   "settings":settings,"streamSettings":ss}
        inbounds.append(inbound)
    return {"log":{"loglevel":"warning"},"inbounds":inbounds,
            "outbounds":[{"protocol":"freedom","tag":"direct"},{"protocol":"blackhole","tag":"block"}]}

def sync(data=None):
    if data is None:
        data = load()
    ws = data["ws"]
    if not any(ws["enabled"].get(p) for p in ("vless","vmess","trojan")):
        subprocess.run(["systemctl","disable","--now",SERVICE], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        CONFIG.unlink(missing_ok=True)
        UNIT.unlink(missing_ok=True)
        subprocess.run(["systemctl","daemon-reload"], check=False)
        return
    ports = [int(ws["ports"][p]) for p in ("vless","vmess","trojan") if ws["enabled"].get(p)]
    if len(ports) != len(set(ports)) or 8181 in ports:
        raise RuntimeError("Conflicto de puertos; no se aplicaron cambios.")
    if ws.get("tls"):
        cert, key = Path(ws.get("cert","")), Path(ws.get("key",""))
        domain = ws.get("domain", "")
        if not domain or not cert.is_file() or not key.is_file():
            raise RuntimeError("TLS activado pero faltan dominio, certificado o clave.")
        subprocess.run(["openssl","x509","-in",str(cert),"-noout","-checkhost",domain],check=True)
        subprocess.run(["openssl","x509","-in",str(cert),"-noout","-checkend","86400"],check=True)
        cert_pub = subprocess.check_output(["openssl","x509","-in",str(cert),"-pubkey","-noout"])
        key_pub = subprocess.check_output(["openssl","pkey","-in",str(key),"-pubout"])
        if cert_pub.strip() != key_pub.strip():
            raise RuntimeError("La clave privada no corresponde al certificado TLS.")
    # Trojan autentica con una contraseña; usamos el mismo UUID de la cuenta
    # para que el usuario tenga una sola credencial en los cuatro protocolos.
    for u in data["users"]:
        u["trojan_password"] = u["uuid"]
    save(data)
    candidate = CONFIG.with_suffix(".candidate.json")
    candidate.write_text(json.dumps(build(data),indent=2)+"\n")
    os.chmod(candidate,0o600)
    try:
        test = subprocess.run([str(XRAY),"run","-test","-config",str(candidate)],text=True,capture_output=True)
        if test.returncode:
            raise RuntimeError("Xray rechazó WS: "+test.stderr[-2500:])
        current_pid = subprocess.run(["systemctl","show","-p","MainPID","--value",SERVICE],text=True,capture_output=True).stdout.strip()
        service_active = subprocess.run(["systemctl","is-active","--quiet",SERVICE]).returncode == 0
        for port in ports:
            probe = subprocess.run(["bash","-lc",f"ss -lntpH '( sport = :{port} )'"],text=True,capture_output=True)
            if probe.stdout.strip():
                import re
                pids = re.findall(r"pid=(\d+)", probe.stdout)
                if not service_active or not pids or any(pid != current_pid for pid in pids):
                    raise RuntimeError(f"Puerto {port} ocupado por otro proceso: {probe.stdout.strip()}")
        unit = f"""[Unit]
Description=Independent Xray WebSocket protocols (isolated from XHTTP)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
ExecStart={XRAY} run -config {CONFIG}
Restart=on-failure
RestartSec=3
LimitNOFILE=1048576

[Install]
WantedBy=multi-user.target
"""
        old = CONFIG.read_bytes() if CONFIG.exists() else None
        old_unit = UNIT.read_bytes() if UNIT.exists() else None
        old_unit_mode = (UNIT.stat().st_mode & 0o777) if UNIT.exists() else 0o644
        ws_was_active = subprocess.run(["systemctl","is-active","--quiet",SERVICE]).returncode == 0
        new = candidate.read_bytes()
        unit_changed = old_unit != unit.encode()
        if old == new and not unit_changed:
            candidate.unlink(missing_ok=True)
            return
        UNIT.write_text(unit); os.chmod(UNIT,0o644)
        backup = CONFIG.with_suffix(".json.backup")
        if old is not None: shutil.copy2(CONFIG,backup)
        candidate.replace(CONFIG); os.chmod(CONFIG,0o600)
        subprocess.run(["systemctl","daemon-reload"],check=True)
        subprocess.run(["systemctl","enable",SERVICE],check=True)
        active = subprocess.run(["systemctl","is-active","--quiet",SERVICE]).returncode == 0
        subprocess.run(["systemctl","restart" if active else "start",SERVICE],check=True)
        if subprocess.run(["systemctl","is-active","--quiet",SERVICE]).returncode != 0:
            raise RuntimeError("xray-ws no quedó activo")
    except Exception:
        if candidate.exists():
            candidate.unlink()
        if 'old' in locals():
            if old is not None:
                CONFIG.write_bytes(old)
                os.chmod(CONFIG,0o600)
            else:
                CONFIG.unlink(missing_ok=True)
            if old_unit is not None:
                UNIT.write_bytes(old_unit)
                os.chmod(UNIT,old_unit_mode)
            else:
                UNIT.unlink(missing_ok=True)
            subprocess.run(["systemctl","daemon-reload"],check=False)
            if old is not None and ws_was_active:
                subprocess.run(["systemctl","restart",SERVICE],check=False)
            elif old is None:
                subprocess.run(["systemctl","disable","--now",SERVICE],check=False)
        raise

def links(data, user, only_proto=None):
    ws=data["ws"]; address=data.get("address",""); host=ws.get("domain",data.get("host",address))
    tls=bool(ws.get("tls")); sec="tls" if tls else "none"; path=ws.get("path",DEFAULT_PATH)
    result=[]
    for proto in ("vless","vmess","trojan"):
        if only_proto and proto != only_proto: continue
        if not ws["enabled"].get(proto): continue
        port=int(ws["ports"][proto]); name=urllib.parse.quote(user["name"],safe="")
        q=urllib.parse.urlencode({"type":"ws","security":sec,"host":host,"path":path,"sni":host if tls else ""})
        if proto=="vless":
            result.append("VLESS-WS: vless://"+user["uuid"]+"@"+address+":"+str(port)+"?"+q+"#"+name)
        elif proto=="vmess":
            obj={"v":"2","ps":user["name"],"add":address,"port":str(port),"id":user["uuid"],"aid":"0","scy":"auto","net":"ws","type":"none","host":host,"path":path,"tls":"tls" if tls else ""}
            result.append("VMESS-WS: vmess://"+base64.b64encode(json.dumps(obj,separators=(",",":")).encode()).decode())
        else:
            result.append("TROJAN-WS: trojan://"+urllib.parse.quote(user["uuid"],safe="")+"@"+address+":"+str(port)+"?"+q+"#"+name)
    return result

def protocol_menu(data, proto):
    while True:
        ws = data["ws"]
        active = bool(ws["enabled"].get(proto))
        state = f"ACTIVO • TCP {ws['ports'].get(proto, 'N/D')}" if active else "NO INSTALADO / DESACTIVADO"
        print(f"\\nANTONIO MX • {proto.upper()} WS")
        print(f"Estado: {state}")
        print("1. Instalar / activar / configurar solo este protocolo")
        print("2. Desactivar solo este protocolo")
        print("3. Ver datos de conexión y estado")
        print("0. Volver")
        choice = ask("Opción", "0")
        if choice == "1":
            configure_protocol(data, proto)
        elif choice == "2":
            disable_protocol(data, proto)
        elif choice == "3":
            print(f"Protocolo: {proto.upper()}")
            print(f"Estado: {'ACTIVO' if active else 'DESACTIVADO'}")
            print(f"Puerto TCP: {ws['ports'].get(proto, 'No configurado')}")
            print(f"TLS compartido: {'Sí' if ws.get('tls') else 'No'}")
        elif choice == "0":
            return
        else:
            print("Opción no válida.")


def main():
    if os.geteuid()!=0:
        raise SystemExit("Ejecuta como root.")
    command=sys.argv[1] if len(sys.argv)>1 else "menu"
    data=load()
    if command=="sync":
        sync(data)
    elif command=="configure":
        configure(data)
    elif command=="configure-tls":
        configure_tls(data)
    elif command=="export":
        if len(sys.argv) < 3:
            raise SystemExit("Uso: vless-ws-manager export NOMBRE [vless|vmess|trojan]")
        user=next((u for u in data["users"] if u["name"]==sys.argv[2]),None)
        if not user:
            raise SystemExit("Usuario no encontrado")
        if user.get("expires_at") is not None and int(user["expires_at"]) <= int(time.time()):
            raise SystemExit("El usuario está vencido; no se genera el enlace.")
        only_proto = sys.argv[3].lower() if len(sys.argv) > 3 else None
        if only_proto and only_proto not in ("vless","vmess","trojan"):
            raise SystemExit("Protocolo no válido")
        if only_proto and not data["ws"]["enabled"].get(only_proto):
            raise SystemExit("Ese protocolo WS está desactivado.")
        if any(data["ws"]["enabled"].get(p) for p in ("vless","vmess","trojan")):
            sync(data)
            for line in links(data,user,only_proto):
                print(line)
    elif command=="configure-protocol":
        if len(sys.argv) < 3:
            raise SystemExit("Uso: vless-ws-manager configure-protocol PROTOCOLO")
        configure_protocol(data,sys.argv[2].lower())
    elif command=="disable-protocol":
        if len(sys.argv) < 3:
            raise SystemExit("Uso: vless-ws-manager disable-protocol PROTOCOLO")
        disable_protocol(data,sys.argv[2].lower())
    elif command=="status":
        main_status(data)
    else:
        while True:
            ws = data["ws"]
            print("\\n╔══════════════════════════════════════════════════════╗")
            print("║       ANTONIO MX • ADMINISTRADOR WS / TLS           ║")
            print("╚══════════════════════════════════════════════════════╝")
            for index, proto in enumerate(("vless", "vmess", "trojan"), 1):
                state = "ACTIVO" if ws["enabled"].get(proto) else "NO INSTALADO"
                port = ws["ports"].get(proto, "—")
                print(f"{index}. {proto.upper():7} • {state} • TCP {port}")
            print("4. Configurar TLS compartido para WS")
            print("5. Estado general de WS")
            print("0. Salir")
            choice = ask("Opción", "0")
            if choice in ("1", "2", "3"):
                protocol_menu(data, ("vless", "vmess", "trojan")[int(choice)-1])
                data = load()
            elif choice == "4":
                configure_tls(data)
                data = load()
            elif choice == "5":
                main_status(data)
            elif choice == "0":
                return
            else:
                print("Opción no válida.")

def main_status(data):
    print(json.dumps(data["ws"],indent=2))
    subprocess.run(["systemctl","status",SERVICE,"--no-pager"],check=False)

if __name__=="__main__":
    try: main()
    except Exception as exc:
        print("ERROR WS:",exc)
        raise SystemExit(1)
