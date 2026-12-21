"""Windows release verification using the actual published program files."""
import os, sys, json, tempfile, zipfile, hashlib, shutil
from pathlib import Path
root=Path(__file__).resolve().parent.parent
feed=root/"preview"
sys.path.insert(0,str(feed))
import studio_updates as U
m=json.loads((feed/U.MANIFEST).read_text(encoding="utf-8"))
assert m["sequence"] == 7 and m["approved"]
assert U.PREVIEW_MANIFEST_URL == "https://raw.githubusercontent.com/csgilber97/gilbert-collective-releases/main/stem-studio/preview/release-manifest.json"
U.verify(feed,m)
with tempfile.TemporaryDirectory() as folder:
    base=Path(folder)
    for seq in (3,4,5,6):
        source=base/f"install{seq}"/"source";source.mkdir(parents=True)
        (source/"app.py").write_text("# original")
        U.write_json(source/U.LOCAL,{"sequence":seq,"version":f"Previous {seq}"})
        keep=source.parent/"user-data.txt";keep.write_text("preserved")
        U.smoke_application(feed,source)
        U.apply(source,feed)
        assert U.version(source)["sequence"]==7
        U.verify(source,m)
        assert keep.read_text()=="preserved"
        U.rollback(source)
        assert U.version(source)["sequence"]==seq
        assert (source/"app.py").read_text()=="# original"
        assert not (source/"mastering.py").exists()
    print("PASS: startup, installation, hash checks and rollback from Preview 3, 4, 4.1 and 5.")
    # Exercise the actual HTTPS check with a controlled transport, then apply a
    # synthetic next release as an already-updated installation.
    class Resp:
        def __init__(self,url,data):self.url=url;self.data=data;self.headers={"Content-Length":str(len(data))}
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def geturl(self):return self.url
        def getcode(self):return 200
        def read(self,n):return self.data[:n]
    class Opener:
        def open(self,req,timeout):
            url=req.full_url
            assert url.startswith(U.PREVIEW_MANIFEST_URL.rsplit("/",1)[0]+"/")
            assert not req.has_header("Authorization")
            name=url.rsplit("/",1)[-1]
            return Resp(url,(feed/name).read_bytes())
    source=base/"existing"/"source";source.mkdir(parents=True)
    (source/"app.py").write_text("# original")
    U.write_json(source/U.LOCAL,{"sequence":6,"version":"Preview 5"})
    stage,manifest=U.check(source,opener=Opener())
    U.verify(stage,manifest)
    U.apply(source,stage)
    assert U.check(source,opener=Opener()) is None
    shutil.rmtree(stage)
    print("PASS: in-app public-channel check, download, install, already-current result.")
# Same archive embedded in the standalone updater, no custom runtime.
with zipfile.ZipFile(Path.cwd()/"StemUpdate.zip","w",compression=zipfile.ZIP_DEFLATED) as z:
    for name in (*m["files"],U.MANIFEST):z.write(feed/name,name)
    z.write(root/"bootstrap"/"apply_update.py","apply_update.py")
with zipfile.ZipFile(Path.cwd()/"StemUpdate.zip") as z:assert z.testzip() is None
