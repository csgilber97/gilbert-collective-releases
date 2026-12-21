"""CI verification for the managed Preview 5.3 payload."""
import json,os,sys,tempfile
from pathlib import Path
root=Path(__file__).resolve().parent.parent
feed=root/"preview"
sys.path.insert(0,str(feed))
os.environ["QT_QPA_PLATFORM"]="offscreen"
import studio_updates as U
m=json.loads((feed/U.MANIFEST).read_text(encoding="utf-8"))
assert m["sequence"]==9 and m["approved"]
U.verify(feed,m)
with tempfile.TemporaryDirectory() as folder:
    source=Path(folder)/"source";source.mkdir()
    (source/"app.py").write_text("# original")
    U.write_json(source/U.LOCAL,{"sequence":8,"version":"Preview 5.2"})
    user=source.parent/"keep.txt";user.write_text("preserve")
    U.smoke_application(feed,source)
    U.apply(source,feed);U.verify(source,m)
    assert U.version(source)["sequence"]==9
    U.rollback(source)
    assert U.version(source)["sequence"]==8 and user.read_text()=="preserve"
    assert not (source/"audio_downloader.py").exists()
print("Update startup, apply and rollback passed.")
