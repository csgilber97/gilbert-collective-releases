"""Paired TLS inventory workspace. No HA credentials, file catalogs or administration."""

import base64, hashlib, json, re, secrets, ssl, threading, time, ipaddress, datetime, os
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from urllib.parse import urlsplit, unquote
from network import peers


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def init(db):
    with db() as c:
        c.executescript("""
  CREATE TABLE IF NOT EXISTS family_devices(name text primary key,invite text,expires real,session text,until real);
  CREATE TABLE IF NOT EXISTS family_writes(request text primary key,item text,device text);
  CREATE TABLE IF NOT EXISTS family_actions(device text, request text, action text, result text, primary key(device,request));
  CREATE TABLE IF NOT EXISTS revisions(item text primary key,n integer);
  CREATE TRIGGER IF NOT EXISTS gc_item_change AFTER UPDATE ON items BEGIN
    INSERT INTO revisions VALUES(new.id,1) ON CONFLICT(item) DO UPDATE SET n=n+1;
  END;
  """)


def admin(db, d):
    with db() as c:
        op = d.get("op", "list")
        if op == "list":
            return dict(
                members=[
                    dict(r)
                    for r in c.execute(
                        "select name,expires,until from family_devices order by name"
                    )
                ],
                peers=peers(c),
            )
        name = str(d.get("name", "")).strip()
        if not name or len(name) > 60:
            raise ValueError("Enter a device name")
        if op == "unpair":
            c.execute("delete from peers where pc=?", (name,))
            return {}
        if op == "revoke":
            c.execute("delete from family_devices where name=?", (name,))
            return {}
        if op != "invite":
            raise ValueError("Invalid action")
        token = secrets.token_urlsafe(18)
        c.execute(
            "insert or replace into family_devices values(?,?,?,NULL,NULL)",
            (name, digest(token), time.time() + 600),
        )
        return dict(code=token)


def certificate(root, host):
    # One-time signing key stays in memory. No persistent LAN certificate authority key.
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID

    try:
        ip = ipaddress.ip_address(host)
        if ip.version != 4 or not ip.is_private or ip.is_unspecified or ip.is_reserved:
            raise ValueError("Private address required")
        san = x509.IPAddress(ip)
    except ValueError:
        if not re.fullmatch(r"[a-zA-Z0-9-]+\.local", host):
            raise ValueError("Choose a private LAN IP or .local hostname")
        san = x509.DNSName(host)
    folder = root / ("tls-" + digest(host)[:12])
    folder.mkdir(mode=0o700, exist_ok=True)
    keyfile = folder / "key.pem"
    cert = folder / "cert.pem"
    ca = folder / "family.cer"
    expired = cert.exists() and x509.load_pem_x509_certificate(
        cert.read_bytes()
    ).not_valid_after_utc <= datetime.datetime.now(datetime.timezone.utc)
    if expired or not cert.exists():
        issuer = ec.generate_private_key(ec.SECP256R1())
        key = ec.generate_private_key(ec.SECP256R1())

        def title(v):
            return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, v)])

        owner = title("Gilbert Family Local " + secrets.token_hex(4))
        now = datetime.datetime.now(datetime.timezone.utc)

        def build(name, k, isca):
            b = (
                x509.CertificateBuilder()
                .subject_name(name)
                .issuer_name(owner)
                .public_key(k.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(days=1))
                .not_valid_after(
                    now + datetime.timedelta(days=365 if not isca else 730)
                )
                .add_extension(
                    x509.BasicConstraints(ca=isca, path_length=0 if isca else None),
                    critical=True,
                )
                .add_extension(
                    x509.KeyUsage(
                        True, False, False, False, False, isca, isca, False, False
                    ),
                    critical=True,
                )
                .add_extension(
                    x509.SubjectKeyIdentifier.from_public_key(k.public_key()), False
                )
                .add_extension(
                    x509.AuthorityKeyIdentifier.from_issuer_public_key(
                        issuer.public_key()
                    ),
                    False,
                )
            )
            if not isca:
                b = b.add_extension(
                    x509.SubjectAlternativeName([san]), False
                ).add_extension(
                    x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False
                )
            return b.sign(issuer, hashes.SHA256())

        ca.write_bytes(
            build(owner, issuer, True).public_bytes(serialization.Encoding.DER)
        )
        with os.fdopen(
            os.open(keyfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb"
        ) as f:
            f.write(
                key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                )
            )
        cert.write_bytes(
            build(title(host), key, False).public_bytes(serialization.Encoding.PEM)
        )
    return cert, keyfile, ca


def listener(s, host, bind="0.0.0.0", port=8443):
    class Mobile(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def setup(self):
            self.request.settimeout(20)
            super().setup()

        def send(self, result, status=200, mime="application/json", cookie=None):
            raw = result if isinstance(result, bytes) else json.dumps(result).encode()
            self.send_response(status)
            for k, v in [
                ("Content-Type", mime),
                ("Content-Length", str(len(raw))),
                ("Cache-Control", "no-store"),
                ("X-Content-Type-Options", "nosniff"),
                ("Referrer-Policy", "no-referrer"),
                (
                    "Content-Security-Policy",
                    "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; media-src 'self' blob:",
                ),
            ]:
                self.send_header(k, v)
            if cookie is not None:
                self.send_header(
                    "Set-Cookie",
                    "__Host-family="
                    + cookie
                    + "; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age="
                    + ("2592000" if cookie else "0"),
                )
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            self.handle_api(False)

        def do_POST(self):
            self.handle_api(True)

        def handle_api(self, post):
            try:
                path = urlsplit(self.path).path
                static = {
                    "/family.js": ("family.js", "text/javascript"),
                    "/family-signin.js": ("family-signin.js", "text/javascript"),
                    "/manifest.webmanifest": (
                        "manifest.webmanifest",
                        "application/manifest+json",
                    ),
                    "/icon.svg": ("icon.svg", "image/svg+xml"),
                    "/sw.js": ("sw.js", "text/javascript"),
                }
                if not post and path in static:
                    file, mime = static[path]
                    return self.send(
                        Path(__file__).with_name(file).read_bytes(), mime=mime
                    )
                if post:
                    if (
                        self.headers.get("X-Family") != "1"
                        or self.headers.get_content_type() != "application/json"
                        or self.headers.get("Origin", "https://" + self.headers["Host"])
                        != "https://" + self.headers["Host"]
                    ):
                        return self.send({}, 403)
                    size = int(self.headers.get("Content-Length", 0))
                    if not 0 < size <= (42000000 if path in ("/api/register", "/api/edit", "/api/analyze") else 9000000):
                        return self.send({}, 413)
                    data = json.loads(self.rfile.read(size))
                if post and path == "/join":
                    token = secrets.token_urlsafe(32)
                    with s.db() as c:
                        changed = c.execute(
                            "update family_devices set session=?,until=?,invite=NULL,expires=NULL where invite=? and expires>?",
                            (
                                digest(token),
                                time.time() + 2592000,
                                digest(data["code"].strip()),
                                time.time(),
                            ),
                        ).rowcount
                    if not changed:
                        return self.send(dict(error="Invite invalid or expired"), 401)
                    return self.send({}, cookie=token)
                cookies = SimpleCookie(self.headers.get("Cookie", ""))
                token = digest(
                    cookies["__Host-family"].value if "__Host-family" in cookies else ""
                )
                with s.db() as c:
                    member = c.execute(
                        "select name from family_devices where session=? and until>?",
                        (token, time.time()),
                    ).fetchone()
                if not post and path == "/":
                    if not member:
                        return self.send(Path(__file__).with_name("family.html").read_bytes(), mime="text/html; charset=utf-8")
                    html=Path(__file__).with_name("index.html").read_text(encoding="utf-8")
                    html=html.replace("<body>",'<body data-family="1">',1).replace("</head>",'<link rel="manifest" href="/manifest.webmanifest"></head>',1)
                    html=html.split("<script>",1)[0]+'<script src="/workspace.js"></script></body></html>'
                    return self.send(html.encode(),mime="text/html; charset=utf-8")
                if not member:
                    return self.send(dict(error="Pair this device"), 401)
                if not post and path == "/scanner-zxing.js":
                    return self.send(Path(__file__).with_name("scanner-zxing.js").read_bytes(),mime="text/javascript; charset=utf-8")
                if not post and path == "/workspace.js":
                    html=Path(__file__).with_name("index.html").read_text(encoding="utf-8")
                    return self.send(html.split("<script>",1)[1].rsplit("</script>",1)[0].encode(),mime="text/javascript; charset=utf-8")
                if post and path == "/api/requests":
                    return self.send(s.requests_center.dispatch(s.db,s.ROOT,data,admin=False))
                if not post and path == "/api/state":
                    state=s.snapshot()
                    # Keep server configuration, printer IP, and driver error detail private.
                    return self.send({k:state[k] for k in ("items","computers","moves","dismissed_jobs")} | {
                        "jobs":[{k:j[k] for k in ("id","item","state","created")} for j in state["jobs"]],
                        "scanner_scope":hashlib.sha256(str(member[0]).encode()).hexdigest()[:24],"printer":bool(state["printer"]),"ai":{"configured":bool(state["ai"]["configured"])}
                    })
                if not post and path.startswith("/api/item/"):
                    detail=s.item_detail(unquote(path.rsplit("/",1)[1]))
                    detail["drive_scans"]=[s.drive_summary(r) for r in detail["drive_scans"]]
                    return self.send(detail)
                if not post and path.startswith("/api/label/"):
                    return self.send(s.label(unquote(path.rsplit("/",1)[1])),mime="image/png")
                if post and path in ("/api/register","/api/edit"):
                    import uuid
                    allowed=(*s.FIELDS,"id","category","location","photos","revision","summary","specs","keywords","objects","remove_photos")
                    d={k:data[k] for k in allowed if k in data}
                    d["_family"]=(member[0],str(uuid.UUID(data["request"])))
                    if path=="/api/edit":
                        if type(d.get("revision")) is not int:raise ValueError("Reload item first")
                        return self.send(dict(id=s.edit(d)))
                    return self.send(dict(id=s.register(d)))
                if post and path == "/api/analyze":
                    return self.send(s.ai_analyze({k:data[k] for k in ("photos","id","photo_ids","category") if k in data}))
                if post and path in ("/api/move","/api/print"):
                    import uuid
                    request=str(uuid.UUID(data["request"]))
                    d={k:data[k] for k in ("item","destination","expected") if k in data}
                    d["_family"]=(member[0],request)
                    if path=="/api/move":
                        s.move(d)
                        return self.send(dict(ok=True))
                    return self.send(dict(job=s.queue(d.get("item"),d["_family"])))
                if post and path in ("/api/retry","/api/dismiss","/api/dismiss-reviewed"):
                    # Same reviewed-job controls as HA; never change sending or sent jobs.
                    with s.db() as c:
                        if path=="/api/dismiss-reviewed":
                            ids=data["jobs"]
                            if not isinstance(ids,list) or not 0<len(ids)<=100:raise ValueError("Choose reviewed jobs")
                            cur=c.execute("UPDATE jobs SET state='dismissed' WHERE state='review' AND id IN ("+','.join('?' for _ in ids)+")",tuple(int(i) for i in ids))
                        else:
                            state="queued" if path=="/api/retry" else "dismissed"
                            cur=c.execute("UPDATE jobs SET state=?,detail='' WHERE id=? AND state='review'",(state,int(data["job"])))
                            if not cur.rowcount:raise ValueError("Job not awaiting review")
                    return self.send(dict(ok=True))
                if post and path in ("/qr","/api/qr"):
                    return self.send(s.IU.decode(data))
                if post and path == "/api/bulk-print":
                    import uuid
                    return self.send(s.queue_bulk(dict(items=data.get("items"),_family=(member[0],str(uuid.UUID(data["request"]))))))
                if not post and path == "/inventory":
                    with s.db() as c:
                        items = s.rows(
                            c,
                            "select id,name,category,location,qr,brand,model,(select min(id) from photos where item=i.id) photo from items i order by created desc,id desc",
                        )
                    with s.db() as c:
                        s.attach_drive_summaries(c,items)
                        computers=s.computer_summaries(c)
                    return self.send(
                        dict(items=items, categories=list(s.CATS), name=member[0], computers=computers)
                    )
                if not post and path.startswith("/api/photo-thumb/"):
                    with s.db() as c:
                        r=c.execute("SELECT data FROM photos WHERE id=?",(int(path.split("/")[-1]),)).fetchone()
                    if r:return self.send(s.inventory_thumb(r[0]),mime="image/jpeg")
                if not post and (path.startswith("/photo/") or path.startswith("/api/photo/")):
                    with s.db() as c:
                        r = c.execute(
                            "select data from photos where id=?",
                            (int(path.split("/")[-1]),),
                        ).fetchone()
                    if r:
                        return self.send(r[0], mime="image/jpeg")
                if not post and path.startswith("/item/"):
                    detail = s.item_detail(path.split("/")[-1])
                    return self.send(dict(item=detail["item"], photos=detail["photos"],
                        drive_scans=[s.drive_summary(r) for r in detail["drive_scans"]] if detail["item"]["category"]=="Hard drive" else []))
                if post and path == "/logout":
                    with s.db() as c:
                        c.execute(
                            "update family_devices set session=NULL,until=NULL where session=?",
                            (token,),
                        )
                    return self.send({}, cookie="")
                if post and path == "/save":
                    allowed = (
                        *s.FIELDS,
                        "id",
                        "category",
                        "location",
                        "photos",
                        "revision",
                    )
                    d = {k: data[k] for k in allowed if k in data}
                    if d.get("id"):
                        if type(d.get("revision")) != int:
                            raise ValueError("Reload item first")
                        d.update(
                            {
                                k: s.item_detail(d["id"])["item"][k]
                                for k in ("summary", "objects", "keywords", "specs")
                            }
                        )
                    d["_family"] = (
                        member[0],
                        str(__import__("uuid").UUID(data["request"])),
                    )
                    return self.send(
                        dict(id=s.edit(d) if d.get("id") else s.register(d))
                    )
                return self.send({}, 404)
            except (ValueError, AssertionError, KeyError, TypeError) as e:
                self.send(dict(error=str(e)[:140] or "Invalid input"), 400)
            except Exception:
                self.send(
                    dict(
                        error="Could not complete request. Check inventory before retrying."
                    ),
                    500,
                )

    cert, key, ca = certificate(s.ROOT, host)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert, key)

    class Secure(ThreadingHTTPServer):
        def get_request(self):
            conn, addr = super().get_request()
            return ctx.wrap_socket(
                conn, server_side=True, do_handshake_on_connect=False
            ), addr

    srv = Secure((bind, port), Mobile)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, ca
