# Changelog

## 0.2.4

- Fix broken left border in label artwork: inset the entire QR bitmap and quiet zone within the frame. Applies to all categories. No change to artwork dimensions, printer settings, QR payloads or database.

## 0.2.3

- Import a v0.2.x SQLite inventory backup (up to 64 MiB) into an entirely empty installation; no overwrite or merge. Photos, IDs, QR payloads, movement and print history preserved. Pending print jobs require manual review. Gemini key and printer IP must be entered separately.
- Add configurable 0–5 mm left label margin, default 3 mm; artwork width unchanged. Physical print test required.
- Update displayed application version.
- Existing local app must remain installed until migration is verified. Private Drive folder mappings are not bundled; imported QR payloads remain unchanged. Windows standalone, cloud sync and family access are not yet available.

## 0.2.2

- Initial GitHub distribution baseline; unified bordered labels, item detail and photo gallery, AI review and Brother printing.
