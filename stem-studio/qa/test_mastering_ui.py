"""Offscreen Windows Qt smoke test, including actual worker and export."""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import sys, tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
import studio as S
import mastering as M
from PySide6.QtWidgets import QFileDialog, QMessageBox

class MasteringUI(unittest.TestCase):
    def test_mastering_workflow(self):
        app=S.QApplication.instance() or S.QApplication([])
        with tempfile.TemporaryDirectory() as temp, patch.object(S,"ROOT",Path(temp)), patch.object(S.models,"gpu",return_value=""), patch.object(QMessageBox,"warning",side_effect=AssertionError):
            src=Path(temp)/"quiet.wav"; dest=Path(temp)/"mastered.mp3"
            t=np.arange(3*44100)/44100
            a=(.018*np.sin(2*np.pi*440*t)).astype(np.float32)
            S.E.sf.write(src,np.column_stack((a,a)),44100,subtype="FLOAT")
            ui=S.Studio();ui.show()
            def idle():
                end=time.monotonic()+45
                while ui.busy and time.monotonic()<end:
                    app.processEvents();time.sleep(.025)
                self.assertFalse(ui.busy)
            try:
                page=ui.mastering_page
                index=next(i for i in range(ui.nav.count()) if ui.nav.item(i).text()=="Mastering Studio")
                ui.nav.setCurrentRow(index);app.processEvents()
                self.assertTrue(page.isVisible())
                self.assertTrue(page.settings().limiter)
                self.assertEqual(page.settings().target,-9)
                with patch.object(QFileDialog,"getOpenFileName",return_value=(str(src),"")):page.open();idle()
                self.assertIsNotNone(page.stats)
                page.controls["target"].setValue(-12);page.undo();self.assertEqual(page.settings().target,-9)
                page.redo();self.assertEqual(page.settings().target,-12)
                page.preset.setCurrentText("Bass Boost")
                self.assertEqual(page.settings().bass,4)
                page.preset.setCurrentText("Volume Only")
                page.render_only();idle()
                self.assertAlmostEqual(page.result.after.lufs,-9,delta=.3)
                with patch.object(page.player,"play") as play:
                    page.match.setChecked(True);page.seek(1);page.preview(True);idle();play.assert_called_once()
                    self.assertIsNotNone(page.sample);self.assertAlmostEqual(page.sample.start,1)
                    page.preview(False);self.assertEqual(play.call_count,2)
                page.eq_graph.grab();page.comp_graph.grab()
                self.assertEqual(len(page.param),8)
                page.format.setCurrentText("MP3")
                with patch.object(QFileDialog,"getSaveFileName",return_value=(str(dest),"")):page.export();idle()
                self.assertTrue(dest.is_file());self.assertLessEqual(M.analyze(dest).true_peak,-1)
                np.testing.assert_array_equal(S.E.sf.read(src,dtype="float32")[0],np.column_stack((a,a)))
            finally:ui.close()
if __name__=="__main__":unittest.main(verbosity=2)
