import sys,tempfile,time,types,unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
import mastering as M
from mastering_playback import Player

class Stop(Exception):pass
class FakeStream:
    def __init__(self,**kw):self.callback=kw["callback"];self.device=kw["device"];self.closed=False
    def start(self):pass
    def abort(self):pass
    def close(self):self.closed=True

class PlaybackTests(unittest.TestCase):
    def test_seek_and_bounded_decode(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"tone.wav"
            M.run(["-v","error","-f","lavfi","-i","sine=frequency=440:duration=4","-c:a","pcm_f32le",path])
            p=Player()
            fake=types.SimpleNamespace(OutputStream=FakeStream,CallbackStop=Stop)
            with patch.dict(sys.modules,{"sounddevice":fake}):
                try:
                    p.play(path,1,2,device=9)
                    self.assertEqual(p.stream.device,9)
                    blocks=[];deadline=time.monotonic()+10
                    while not p.ended and time.monotonic()<deadline:
                        out=np.zeros((2048,2),np.float32)
                        try:p.stream.callback(out,len(out),None,None)
                        except Stop:break
                        if np.any(out):blocks.append(out.copy())
                        time.sleep(.005)
                    self.assertTrue(p.ended)
                    self.assertAlmostEqual(p.position,2,delta=.001)
                    self.assertGreater(len(blocks),10)
                    self.assertLessEqual(len(blocks),24)
                    p.play(path,3,3.5,device=9)
                    self.assertEqual(p.position,3)
                    self.assertTrue(p.playing)
                finally:p.stop()
            self.assertFalse(p.playing);self.assertIsNone(p.proc)
if __name__=="__main__":unittest.main()
