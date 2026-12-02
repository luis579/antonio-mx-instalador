# ANTONIO MX - Instalador VLESS XHTTP

Instalador automático para VPS Ubuntu/Debian **x86_64**. Este repositorio queda dedicado exclusivamente a VLESS XHTTP; no instala ni administra BTUN/BHTTP.

## Configuración VLESS

- Transporte: **XHTTP**.
- Seguridad: **none** (sin TLS).
- Puerto TCP: **8181**.
- Dominio predeterminado: `ionox.antoniomx.blog`.
- Xray-core se instala mediante el instalador oficial utilizado por el script VLESS.
- Administrador de usuarios con UUID automático o manual, enlaces, JSON y vencimientos.

El script original `instalar-vless-xhttp.sh` se conserva sin cambios.

## Dominio

El instalador automático configura `ionox.antoniomx.blog` como dirección y host de VLESS. Antes de conectar clientes, crea un registro DNS **A** para ese dominio apuntando a la IP pública de la VPS.

## Instalación

Ejecutar como root en una VPS Ubuntu/Debian x86_64:

```bash
curl -fsSL https://raw.githubusercontent.com/luis579/antonio-mx-instalador/main/install-all.sh -o /root/install-all.sh && bash /root/install-all.sh
```

El instalador descarga y ejecuta únicamente `instalar-vless-xhttp.sh`. No descarga, instala ni inicia componentes BTUN/BHTTP.

## Administrador VLESS

Después de instalar:

```bash
vless-xhttp-manager
```

Desde el menú puedes crear usuarios, generar enlaces/JSON, consultar vencimientos y eliminar usuarios.

## Puerto TCP

| Servicio | Puerto | Destino |
|---|---:|---|
| VLESS XHTTP | 8181 | Xray-core |

Permite TCP 8181 también en el firewall externo del proveedor de VPS.

## Nota importante sobre TLS

La configuración VLESS incluida utiliza `security: none`. Por tanto, esta instalación **no configura TLS ni certificados**. No debe confundirse con VLESS XHTTP protegido mediante HTTPS/REALITY.

## Compatibilidad

El instalador está preparado para VPS Ubuntu/Debian x86_64.
