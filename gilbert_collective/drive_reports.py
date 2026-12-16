"""Validated, additive drive-summary imports. Never imports file paths or contents."""
import datetime, re, json, uuid

COUNTS=("files","folders","empty_folders","photos","videos","documents","other","bytes","errors","skipped_links")
def init_scans(db):
    with db() as c:
        c.execute("CREATE TABLE IF NOT EXISTS drive_scans(scan_id TEXT PRIMARY KEY,item TEXT NOT NULL REFERENCES items(id),created TEXT NOT NULL,report TEXT NOT NULL)")
        c.execute("CREATE INDEX IF NOT EXISTS drive_scans_item ON drive_scans(item,created)")

def import_scan(db, d, approved=False):
    if not isinstance(d,dict) or d.get("schema")!=1:
        raise ValueError("Unsupported drive report.")
    item=str(d.get("asset_id",""))
    if not re.fullmatch(r"(?:HD|PC)-\d{3,}",item):raise ValueError("Invalid storage owner ID.")
    pc_index=item.startswith("PC-")
    scan_id=str(uuid.UUID(str(d.get("scan_id",""))))
    stamp=datetime.datetime.fromisoformat(str(d["created"]).replace("Z","+00:00"))
    if stamp.tzinfo is None:raise ValueError("Report must have a time zone.")
    stamp=stamp.astimezone(datetime.timezone.utc).isoformat(timespec="seconds")
    def bounded(k,n=250):
        x=d.get(k,"")
        if not isinstance(x,str) or len(x)>n:raise ValueError("Invalid "+k)
        return x.strip()
    def number(v):
        if type(v)!=int or not 0<=v<=2**63-1:raise ValueError("Invalid count.")
        return v
    counts=d.get("counts")
    if not isinstance(counts,dict):raise ValueError("Missing counts.")
    counts={k:number(counts[k]) for k in COUNTS}
    if sum(counts[k] for k in ("photos","videos","documents","other"))!=counts["files"] or counts["empty_folders"]>counts["folders"]:
        raise ValueError("Inconsistent report counts.")
    report={"schema":1,"asset_id":item,"scan_id":scan_id,"created":stamp,
            **{k:bounded(k) for k in ("model","serial","bus","health","operational_status")},
            "capacity_bytes":number(d.get("capacity_bytes")), "counts":counts,
            "status":"partial" if counts["errors"] or counts["skipped_links"] else "indexed"}
    if "volume_free_bytes" in d or "volume_total_bytes" in d:
        free=number(d.get("volume_free_bytes")); total=number(d.get("volume_total_bytes"))
        if free>total:raise ValueError("Invalid volume free space.")
        report.update(volume_free_bytes=free,volume_total_bytes=total)
    if pc_index:
        if d.get("scan_scope")!="computer_files" or d.get("scanned_on_pc")!=item or not re.fullmatch("[A-Z]",str(d.get("volume_letter",""))):
            raise ValueError("Computer index must identify its original workstation and volume.")
        report.update(scan_scope="computer_files",scanned_on_pc=item,volume_letter=d["volume_letter"])
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        row=c.execute("SELECT category,serial FROM items WHERE id=?",(item,)).fetchone()
        if not row or row["category"]!=("Computer" if pc_index else "Hard drive"):raise ValueError("Select an existing registered storage owner.")
        # A retry of an already accepted scan is idempotent, including a scan
        # accepted by physical identity review. Do not recalculate its identity.
        existing=c.execute("SELECT report FROM drive_scans WHERE scan_id=?",(scan_id,)).fetchone()
        if existing:
            prior=json.loads(existing[0])
            if {k:v for k,v in prior.items() if k!="identity"}!=report:
                raise ValueError("Scan ID already exists with different data.")
            return prior
        old=(row["serial"] or "").strip()
        new=report["serial"]
        unknown={"","unknown","n/a","na","none"}
        if not pc_index and not approved and old.casefold() not in unknown and new.casefold() not in unknown and old.casefold()!=new.casefold():
            raise ValueError("Hardware serial does not match the inventory record. Verify the drive first.")
        report["identity"]="serial matched" if old.casefold() not in unknown and old.casefold()==new.casefold() else "user-confirmed ID; serial not verified"
        if pc_index: report["identity"]="computer-owned volume; not a separate HD asset"
        elif approved: report["identity"]="physical identity confirmed by paired desktop; original sticker serial preserved"
        encoded=json.dumps(report,sort_keys=True)
        c.execute("INSERT INTO drive_scans VALUES (?,?,?,?)",(scan_id,item,stamp,encoded))
    return report
