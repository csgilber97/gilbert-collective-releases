# Changelog

## 0.4.11 (Home Assistant)

- Administrator Email diagnostics in Family Requests: independently test verified SMTP connectivity, authentication, and delivery to the sender or an active family member. Passwords and raw SMTP replies are never displayed.
- Persist stage-specific delivery diagnostics and last-attempt timestamps. Known failures before submission are marked failed; uncertain submission still requires manual review. An error during SMTP shutdown cannot erase a successful DATA acknowledgment. Existing requests and pairings are retained.

## 0.4.10

- Standalone family browser sign-in, branded for The Gilbert Collective. The existing paired HTTPS server, household database, and already-paired iPhones are unchanged.
- Family browser access in the HA administrator workspace automatically displays the existing address, with Open, Copy, certificate and single-use browser invitation controls. No new network port or HA login for family members.

## 0.4.9

- Storage meter fill and donut charts now represent occupied space, with explicit used and free values. Existing scan reports are not changed.
- Family Requests navigation now has an envelope icon matching the other sections. Existing requests, family members and settings are retained.

## 0.4.8

- Family Requests: household directory, storage ownership, request an item or specific contents, shared status tracking and central SMTP email outbox.
- Existing inventory and pairings retained; install Home Assistant before the Windows update. Reopen the paired phone workspace. Configure SMTP once on the add-on.
- Backend tests passed with a mock mail transport. Actual client and email delivery verification remains necessary.

## 0.4.7 (Windows only)

- Inventory photo viewer navigation, photo count and keyboard controls.

## 0.4.6

- Live barcode/QR scanner for the paired phone workspace, with local ZXing decoding, torch/zoom where supported, manual/photo fallback and feedback. Batch location mode retains its destination, queues unsent moves, records movement history and guards against duplicates and conflicting moves.
- Human-readable QR payloads retain the permanent asset ID; existing labels and legacy links still resolve. Larger QR codes and description/contents fonts preserve the familiar label layout. Very long descriptions are abbreviated to fit printable tape.
- Bulk label reprint by category, location and last-sent status. Location-only changes do not invalidate labels. Printer driver success still requires physical verification.
- Windows persistent, pairing-scoped inventory thumbnail/original and detail caches; lazy visible-card loading, background prefetch and independent read-only bridge lanes. The first cache fill still requires HA. No changes to existing drive catalogs, pairing or physical disk images.
- Actual iPhone camera, Windows WebView2 and Brother printer hardware remain to be verified. Install the HA update before the Windows update.

## 0.4.5

- Windows SMART diagnostics and optional ATA self-tests via separately installed Smartmontools. Actual adapter support and administrator permissions vary.
- Central HA thumbnail library with configurable 20 GB budget and 30 GB disk reserve, resumable desktop generation and uploads, shared preview availability indicators.
- Compact inventory and detail-gallery previews, original photographs loaded on demand.
- Safe eject after accepted report and verified local catalog; catalog transfers can continue after removal. Active thumbnail jobs and known SMART tests block eject.
- Hardware and large-library performance validation still needed. Existing inventory and catalogs are preserved.

## 0.4.4

- Shared paired-phone registration, QR lookup, moves and printing.
- Windows Drive Stats Central and Overview archive progress, measured storage, indexed counts and sortable drive diagnostics.
- Automatic drive detection and guarded safe eject; Windows may decline removal.
- Shared scan-summary refresh, resumable catalog transfers, stale-label protection and file-type icons.
- Preserves inventory, pairing and catalogs. Physical USB, printer and iPhone hardware testing pending; genuine serial conflicts still require review.

## 0.4.3

- Computer-centered desktop layout, compact expandable other computers, and separate live versus saved storage.
- Independent desktop sidebar scrolling with integrated update and rollback controls.
- Print label in Drive Studio, replacing redundant navigation.
- HA and paired family phones show expandable per-computer storage reports and check-in status without exposing indexed file paths.
- Preserve existing 0.4.2 indexes, inventory photos, printer setup and pairings.

## 0.4.2

- Drive diagnostics, twelve-photo saves, collapsible disk rows, PC-owned volume indexes, local photo thumbnails and sync improvements.

## 0.4.0

- Register connected Windows computers and synchronize approved file metadata for offline search. Allow storage for catalog copies and restrict the Samba share.
- Add optional private HTTPS family inventory, camera picker, QR lookup and revocable device pairing. No public domain required.
- Add optional MQTT discovery for HA dashboards and automations. Preserve existing HA ingress and camera workflows.
- Preserve a pre-upgrade backup. See the Documentation tab for setup.

## 0.3.1

- Enable the matching Windows workspace bridge through the existing authenticated Samba connection. Use a separate workspace key; the scan-only key remains unchanged. No new network listener.
- Store a verified owner-only SQLite backup of existing inventory, photos and history on the app data volume before starting the new version. Do not restore or replace the live database.
- Add drive report graphs and robust PNG label preview; preserve QR payloads and existing inventory IDs.
- Workspace responses may contain private inventory data. Restrict Samba access to trusted accounts; HMAC signing is not encryption. Do not publish keys or expose Samba to the internet.

## 0.3.0

- New dark charcoal/navy and emerald workspace, optional light mode saved per browser, responsive sidebar, global inventory search and refresh.
- Live inventory metrics, category distribution, clickable category cards, recent movements, configuration indicators, drive overview and scan-report cards.
- Preserves existing HA ingress authentication, inventory APIs, SQLite data, Gemini settings, existing QR payloads, Brother label artwork and printing.
- This HA-first release is the visual redesign, not completion of the standalone desktop, SMART or recovery roadmap. Actual HA installation and device rendering require verification.

## 0.2.7 development

- Separate signed local workspace bridge for inventory, item details, photos, registration, editing, Gemini analysis, labels and print queue; no browser navigation or network listener. Explicit per-scan serial mismatch review; sticker serial unchanged. Separate full-access workspace key. No family access or live QR changes. Development only, deployment unverified.

## 0.2.6

- Local Windows automatic scan-summary synchronization through the existing authenticated Samba share. One-time pairing key, signed inbox and receipts, retry on reconnect. No new network ports. Existing JSON import retained. No file paths or content shared.
- 23 additional preloaded inventory categories, suggested subtypes and specification fields in registration. Existing IDs unchanged. Custom category editing and typed custom fields are not yet implemented.
- Desktop 0.2.6 retains previous local catalogs; matching scan summaries can be sent without rescanning. Windows/HA end-to-end deployment not yet tested.

## 0.2.5

- New monochrome HD labels: upper-right QR, name, capacity, Windows-reported health, scanned-volume free space, photo/video/document counts, scan date and interface. SATA default; IDE and other choices selectable. Unscanned values are unknown, partial counts marked +. Existing QR payloads preserved. No standalone family links yet.
- Import Windows JSON scan reports into existing hard drive records through authenticated HA Ingress. Serial mismatch rejected, scan history retained, old backups supported. Report covers one mounted volume, not every partition or SMART self-test. No new exposed port.
- Label drawing and example QR decoding tested locally; full HA update and physical printer testing pending.

## 0.2.4

- Fix broken left border in label artwork: inset the entire QR bitmap and quiet zone within the frame. Applies to all categories. No change to artwork dimensions, printer settings, QR payloads or database.

## 0.2.3

- Import a v0.2.x SQLite inventory backup (up to 64 MiB) into an entirely empty installation; no overwrite or merge. Photos, IDs, QR payloads, movement and print history preserved. Pending print jobs require manual review. Gemini key and printer IP must be entered separately.
- Add configurable 0–5 mm left label margin, default 3 mm; artwork width unchanged. Physical print test required.
- Update displayed application version.
- Existing local app must remain installed until migration is verified. Private Drive folder mappings are not bundled; imported QR payloads remain unchanged. Windows standalone, cloud sync and family access are not yet available.

## 0.2.2

- Initial GitHub distribution baseline; unified bordered labels, item detail and photo gallery, AI review and Brother printing.
