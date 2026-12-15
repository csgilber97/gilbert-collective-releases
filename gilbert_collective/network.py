"""Workspace-only replication. The scan-only inbox remains summary-only."""

import hashlib, json, re, time, uuid, zlib
from sync_client import canonical


def init(db):
    with db() as c:
        c.executescript("""
  CREATE TABLE IF NOT EXISTS peers(pc text primary key,device text unique,host text,seen real,state text,asset text);
  CREATE TABLE IF NOT EXISTS catalogs(sid text primary key,pc text,report text,pages integer default 0,entries integer default 0,errors integer default 0,complete integer default 0);
  CREATE TABLE IF NOT EXISTS parts(sid text,n integer,digest text,data blob,primary key(sid,n));
  """)


def peers(c):
    return [
        dict(r, online=time.time() - r["seen"] < 75)
        for r in c.execute("select pc,host,seen,state,asset from peers order by pc")
    ]


def stats(db):
    with db() as c:
        p = peers(c)
        row = c.execute(
            "select count(*),count(case when category='Hard drive' then 1 end),(select count(*) from photos) from items"
        ).fetchone()
        result = dict(
            items=row[0],
            drives=row[1],
            photos=row[2],
            online=sum(x["online"] for x in p),
            scanning=any(x["online"] and x["state"] == "running" for x in p),
            waiting=any(x["online"] and x["state"] == "complete" for x in p),
        )
        r = c.execute(
            "select item,scan_id from drive_scans order by rowid desc limit 1"
        ).fetchone()
        result.update(last_drive=r[0] if r else "None", last_scan=r[1] if r else "None")
        return result


def dispatch(db, action, d):
    pc = d["pc"]
    device = str(uuid.UUID(d["device"]))
    if not re.fullmatch("PC-[0-9]{3,}", pc):
        raise ValueError("Select a registered PC in Settings")
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        if not c.execute(
            "select 1 from items where id=? and category='Computer'", (pc,)
        ).fetchone():
            raise ValueError("Register this computer in Inventory before pairing")
        prev = c.execute("select device from peers where pc=?", (pc,)).fetchone()
        if prev and prev[0] != device:
            raise ValueError(
                "PC ID already belongs to another workstation. Review pairing in HA."
            )
        if action == "heartbeat":
            if d["state"] not in ("idle", "running", "complete", "cancelled", "error"):
                raise ValueError("Invalid state")
            c.execute("delete from peers where device=? and pc<>?", (device, pc))
            c.execute(
                "insert or replace into peers values (?,?,?,?,?,?)",
                (
                    pc,
                    device,
                    str(d["host"])[:90],
                    time.time(),
                    d["state"],
                    str(d.get("asset", ""))[:20],
                ),
            )
            return dict(
                peers=peers(c),
                catalogs=[
                    dict(x)
                    for x in c.execute(
                        "select sid,pages from catalogs where complete=1"
                    )
                ],
                seen=time.time(),
            )
        if not prev:
            raise ValueError("Register workstation first")
        sid = str(uuid.UUID(d["sid"]))
        meta = c.execute("select * from catalogs where sid=?", (sid,)).fetchone()
        if action == "catalog_read":
            if not meta or not meta["complete"]:
                raise ValueError("Catalog not published")
            part = c.execute(
                "select data,digest from parts where sid=? and n=?", (sid, d["n"])
            ).fetchone()
            if not part:
                raise ValueError("No such page")
            return dict(
                report=json.loads(meta["report"]),
                data=json.loads(zlib.decompress(part[0])),
                digest=part[1],
                pages=meta["pages"],
            )
        if meta and meta["pc"] != pc:
            raise ValueError("Scan ID belongs to another PC")
        if action == "catalog_start":
            report = d["report"]
            approved = c.execute(
                "select report from drive_scans where scan_id=?", (sid,)
            ).fetchone()
            if not approved:
                raise ValueError("Wait for HA scan approval")
            expected = json.loads(approved[0])
            if report["scan_id"] != sid or any(
                report[k] != expected[k]
                for k in ("asset_id", "counts", "capacity_bytes", "serial")
            ):
                raise ValueError("Scan summary differs from accepted report")
            if report.get("scanned_on_pc", pc) != pc:
                raise ValueError("Send catalog from original workstation")
            if expected["asset_id"].startswith("PC-") and (
                expected["asset_id"] != pc
                or report.get("scan_scope") != "computer_files"
                or report.get("volume_letter") != expected.get("volume_letter")
                or report.get("scanned_on_pc") != pc
            ):
                raise ValueError("Computer catalog must match its accepted workstation and volume")
            if not meta:
                c.execute(
                    "insert into catalogs(sid,pc,report) values (?,?,?)",
                    (sid, pc, json.dumps(report)),
                )
            elif json.loads(meta["report"]) != report:
                raise ValueError("Scan already exists with different metadata")
            return meta["pages"] if meta else 0
        if action != "catalog_write" or not meta:
            raise ValueError("Unknown upload")
        data = d["data"]
        n = d["n"]
        raw = canonical(data)
        digest = hashlib.sha256(raw).hexdigest()
        if len(raw) > 8000000 or digest != d["digest"]:
            raise ValueError("Page integrity error")
        if n < meta["pages"]:
            if (
                c.execute(
                    "select digest from parts where sid=? and n=?", (sid, n)
                ).fetchone()[0]
                != digest
            ):
                raise ValueError("Conflicting page")
            return n + 1
        if n != meta["pages"] or meta["complete"]:
            raise ValueError("Unexpected page")
        entries, errors = data
        if any(
            not isinstance(row, list) or len(row) != size or not isinstance(row[0], str)
            for rows, size in ((entries, 5), (errors, 2))
            for row in rows
        ):
            raise ValueError("Invalid metadata")
        ne = meta["entries"] + len(entries)
        nr = meta["errors"] + len(errors)
        counts = json.loads(meta["report"])["counts"]
        total = counts["files"] + counts["folders"]
        if (
            ne > total
            or nr > counts["errors"]
            or not (entries or errors)
            and (nr or ne)
        ):
            raise ValueError("Unexpected row count")
        done = ne == total and nr == counts["errors"]
        c.execute(
            "insert into parts values(?,?,?,?)", (sid, n, digest, zlib.compress(raw, 3))
        )
        c.execute(
            "update catalogs set pages=?,entries=?,errors=?,complete=? where sid=?",
            (n + 1, ne, nr, done, sid),
        )
        return n + 1
