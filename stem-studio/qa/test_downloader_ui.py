import os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import studio as S
from PySide6.QtWidgets import QMessageBox

class UI(unittest.TestCase):
    def test_navigation_and_routing(self):
        app=S.QApplication.instance() or S.QApplication([])
        with tempfile.TemporaryDirectory() as tmp,patch.object(S,"ROOT",Path(tmp)),patch.object(S.models,"gpu",return_value=""),patch.object(QMessageBox,"warning",side_effect=AssertionError):
            ui=S.Studio();ui.show();app.processEvents()
            try:
                self.assertEqual(ui.nav.item(0).text(),"Audio Downloader")
                self.assertEqual(ui.nav.currentRow(),0)
                page=ui.cards[0]
                self.assertTrue(page.isVisible())
                self.assertEqual(page.fmt.currentText(),"MP3")
                page.urls.setPlainText("https://example.com/test")
                page.permission.click();self.assertEqual(page.permission.text(),"Permission confirmed")
                self.assertEqual(page.request().bitrate,"320")
                self.assertTrue(page.full.isChecked())
                self.assertTrue(page.range_fields.isHidden())
                self.assertIsNone(page.request().start)
                self.assertIsNone(page.request().end)
                page.trim.click();app.processEvents()
                self.assertTrue(page.range_fields.isVisible())
                self.assertEqual(page.request().end,60)
                self.assertFalse(page.playlist.isEnabled())
                page.full.click();app.processEvents()
                self.assertTrue(page.range_fields.isHidden())
                self.assertIsNone(page.request().end)
                self.assertTrue(page.playlist.isEnabled())
                self.assertTrue(page.permission.isChecked())
                p=Path(tmp)/"download.mp3";p.touch()
                page.completed(p);page.drain()
                page.send("library")
                self.assertEqual(ui.nav.currentItem().text(),"Music Library")
                self.assertEqual(ui.library_rows.count(),1)
                page.send("stems")
                self.assertEqual(ui.nav.currentItem().text(),"AI Separation")
                self.assertEqual(ui.pending[0][0],p)
                with patch.object(ui.mastering_page,"load_path") as load:
                    page.send("master");load.assert_called_once_with(p)
                self.assertEqual(ui.nav.currentItem().text(),"Mastering Studio")
                ui.go("Dance Editor");self.assertEqual(ui.nav.currentRow(),1)
            finally:ui.close()
if __name__=="__main__":unittest.main(verbosity=2)
