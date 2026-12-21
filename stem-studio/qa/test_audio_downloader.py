import os, tempfile, unittest, threading, json
from pathlib import Path
from unittest.mock import patch
from http.server import SimpleHTTPRequestHandler,ThreadingHTTPServer
import functools
import audio_downloader as D
import mastering as M

class DownloaderTests(unittest.TestCase):
    def test_requests(self):
        root=Path("downloads")
        for url in ("--exec=bad","file:///C:/secret","https://user:pass@host/file","https://example.com/a b"):
            with self.assertRaises(ValueError):D.Request((url,),root).validate()
        with self.assertRaises(ValueError):D.Request(("https://example.com",),root,playlist=True,start=1,end=2).validate()
        with self.assertRaises(ValueError):D.Request(("https://example.com",),root,start=3,end=2).validate()
        engine=D.Downloader(root)
        with patch.object(engine,"base",return_value=["yt-dlp"]):
            opts=engine.options(D.Request(("https://example.com",),root,start=1,end=3))
            self.assertIn("*1-3",opts);self.assertIn("320K",opts)
            self.assertEqual(opts.count("--output"),1)

    @unittest.skipUnless(os.environ.get("STEM_TEST_DOWNLOADER")=="1","Enable the isolated engine integration test in CI")
    def test_authorized_local_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);media=root/"media";media.mkdir()
            M.run(["-v","error","-f","lavfi","-i","sine=frequency=440:duration=2","-c:a","pcm_s16le",media/"tone.wav"])
            server=ThreadingHTTPServer(("127.0.0.1",0),functools.partial(SimpleHTTPRequestHandler,directory=str(media)))
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                engine=D.Downloader(root/"engine");cancel=threading.Event();logs=[]
                engine.setup(cancel,logs.append)
                self.assertTrue(engine.installed())
                r=D.Request((f"http://127.0.0.1:{server.server_port}/tone.wav",),root/"output")
                result=[]
                failed=engine.download(r,cancel,logs.append,result.append)
                self.assertFalse(failed,"\n".join(logs[-30:]))
                self.assertEqual(len(result),1,"\n".join(logs[-30:]))
                self.assertTrue(result[0].is_file())
                self.assertAlmostEqual(M.probe(result[0]).duration,2,delta=.2)
            finally:server.shutdown();server.server_close()

if __name__=="__main__":unittest.main(verbosity=2)
