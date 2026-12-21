"""Synthetic audio tests; no model downloads or sound hardware needed."""
import unittest, tempfile, hashlib
from pathlib import Path
from dataclasses import replace
import numpy as np
import mastering as M

class MasterTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.dir=Path(self.temp.name)
    def tearDown(self): self.temp.cleanup()
    def make(self, name="source.wav", spike=False, silence=False, mono=False):
        path=self.dir/name
        # Dynamic source at -35 dBFS nominal with one unusually loud transient.
        sr=44100; t=np.arange(sr*5)/sr
        a=.02*np.sin(2*np.pi*440*t)
        if spike:a[2*sr:2*sr+40]=.88
        if silence:a=np.concatenate([np.zeros(sr),a,np.zeros(sr)])
        a=np.asarray(a if mono else np.stack((a,a),axis=1),dtype="<f4")
        raw=self.dir/"raw.bin"; raw.write_bytes(a.tobytes())
        M.run(["-v","error","-y","-f","f32le","-ar",sr,"-ac",1 if mono else 2,"-i",raw,"-c:a","pcm_f32le",path])
        return path
    def digest(self,p):return hashlib.sha256(p.read_bytes()).hexdigest()
    def render(self,p,s=M.Settings(),name="work"):
        d=self.dir/name;d.mkdir();return M.master(p,d,s)
    def test_clean_normalize(self):
        p=self.make(); old=self.digest(p); r=self.render(p)
        self.assertAlmostEqual(r.after.lufs,-9,delta=.2)
        self.assertLessEqual(r.after.true_peak,-1)
        self.assertAlmostEqual(r.duration,5,delta=.01)
        self.assertEqual(self.digest(p),old)
        # No active processing apart from one constant gain.
        orig=M.excerpt(p); new=M.excerpt(r.path)
        np.testing.assert_allclose(new,orig*M.db(r.gain),atol=3e-6)
    def test_single_peak_does_not_hold_back_recording(self):
        p=self.make(spike=True)
        limited=self.render(p,name="limited")
        safe=self.render(p,replace(M.Settings(),limiter=False),name="safe")
        self.assertGreater(limited.after.lufs,safe.after.lufs+10)
        self.assertGreater(limited.after.lufs,-11)
        self.assertLessEqual(limited.after.true_peak,-1)
        self.assertLessEqual(safe.after.true_peak,-1)
        self.assertAlmostEqual(limited.duration,5,delta=.01)
        # Verify the rest of the mix has been lifted dramatically.
        a=M.excerpt(limited.path);b=M.excerpt(safe.path)
        self.assertGreater(np.max(abs(a[:44100])),np.max(abs(b[:44100]))*3)
    def test_export_and_no_overwrite(self):
        p=self.make(spike=True);r=self.render(p)
        for ext in (".wav",".mp3",".flac",".m4a"):
            with self.subTest(ext=ext):
                out=self.dir/("saved"+ext)
                stats=M.save(r,out,-1)
                self.assertLessEqual(stats.true_peak,-1)
                self.assertTrue(out.exists())
                old=self.digest(out)
                with self.assertRaises(FileExistsError):M.save(r,out,-1)
                self.assertEqual(self.digest(out),old)
        with self.assertRaises(FileExistsError):M.save(r,p,-1)
    def test_trim_eq_compressor(self):
        p=self.make(silence=True)
        s=replace(M.Settings(),trim=True,bass=2,eq=(1,0,0,0,0,0,0,0,0,0),
                  parametric=((440,2,1),(1000,0,1),(6000,0,1)),compressor=True,
                  width=120,balance=10,hum=60,noise=4,declip=True,fade_in=.1,fade_out=.2)
        r=self.render(p,s)
        self.assertGreater(r.start,.8);self.assertLess(r.duration,5.3)
        self.assertGreater(r.duration,4.7);self.assertLessEqual(r.after.true_peak,-1)
    def test_mono_and_manual(self):
        p=self.make(mono=True)
        r=self.render(p,replace(M.Settings(),mode="Manual",gain=6))
        self.assertEqual(M.probe(r.path).channels,1)
        self.assertAlmostEqual(r.after.peak-r.before.peak,6,delta=.1)
    def test_invalid_settings(self):
        with self.assertRaises(ValueError):M.validate(replace(M.Settings(),target=float("nan")))
    def test_silent(self):
        p=self.dir/"silence.wav"
        M.run(["-v","error","-f","lavfi","-i","anullsrc=r=44100:cl=stereo","-t","2",p])
        r=self.render(p)
        self.assertFalse(np.any(M.excerpt(r.path)))
        self.assertIn("measurement gate",r.note)
    def test_peak_mode(self):
        p=self.make()
        r=self.render(p,replace(M.Settings(),mode="Peak"))
        self.assertAlmostEqual(r.after.true_peak,-1,delta=.3)
    def test_quick_uses_full_recording_gain(self):
        p=self.make();stats=M.analyze(p);info=M.probe(p)
        d=self.dir/"preview";d.mkdir()
        r=M.quick_preview(p,d,M.Settings(),stats,1.25,1.5,info)
        self.assertAlmostEqual(r.start,1.25);self.assertAlmostEqual(r.duration,1.5,delta=.01)
        self.assertAlmostEqual(r.gain,-9-stats.lufs)
        self.assertLessEqual(r.after.true_peak,-1)
        np.testing.assert_allclose(M.excerpt(r.path,0,1),M.excerpt(p,1.25,1)*M.db(r.gain),atol=3e-5)
    def test_envelope_silence(self):
        p=self.make(silence=True);data,step=M.envelope(p,M.probe(p),100)
        self.assertGreater(len(data),95);self.assertTrue(np.isfinite(data).all())
        self.assertEqual(data[0],0);self.assertGreater(data.max(),.01)
    def test_all_filter_types(self):
        p=self.make();info=M.probe(p)
        s=replace(M.Settings(),filter_types=(*M.FILTER_TYPES,"Bell","Bell"),compressor=True,knee=6,makeup=2)
        d=self.dir/"filters";d.mkdir()
        r=M.quick_preview(p,d,s,M.analyze(p),1,2,info)
        self.assertLessEqual(r.after.true_peak,-1)
    def test_spectrum(self):
        p=self.make();a=M.excerpt(p);s=M.spectrum(a)
        self.assertEqual(len(s),64);self.assertTrue(np.isfinite(s).all())
if __name__=="__main__":unittest.main(verbosity=2)
