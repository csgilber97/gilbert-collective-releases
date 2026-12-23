# Gilbert Collective 0.4.5

## Existing installation

Keep an HA backup before upgrading. Use the existing add-on, not a second inventory. The first launch keeps a verified pre-0.4.0 SQLite copy in add-on data. The existing Home Assistant camera, label and printing UI remains under authenticated ingress. Portable inventory exports include items, photos, moves and drive summaries. They exclude paired devices, desktop paths, sessions and credentials. Import still requires a blank inventory and a file up to 64 MiB. Keep full HA backups as well.

## Windows

Update the HA app to 0.4.5 first. Use Check for updates in the existing managed Windows desktop. Close other copies. Back up DesktopPreview first. In HA register one Computer per workstation. In each Windows Settings page select its own PC ID, authenticated Samba sync folder, workspace and scan pairing keys, then enable sync. Retain existing keys when already paired.

Use only a private restricted SMB share with encryption and trusted accounts. A signature verifies messages and does not hide metadata from users of the share. Workspace access gives inventory and approved file path access. Existing completed catalogs are included. Never expose SMB or add-on ports to the internet. Leave sync off on computers that should not receive indexes. Allow space on HA and each PC for all historical catalogs.

Check both PCs appear in Computers. Last seen is based on acknowledged check-ins. A report receipt and full catalog publication are separate. Let the clients run through another cycle and check the catalog count, then verify a known path in File Explorer with its original drive disconnected. Originals stay local. If a replaced PC reports a pairing collision, disable sync on the old PC before clearing its assignment in HA Settings. A scan completion chime asks you to review errors and safely eject. Verify each replacement drive label before starting the next scan.

## Family browser workspace without HA accounts

The separate family browser listener is off by default. If your iPhone is already paired, reuse its existing address, port and certificate; no new server is needed. No purchased domain or hosted service is required. Reserve a private LAN IPv4 address for HA. In the add-on Configuration set family_host to that address without a scheme, map 8443/tcp to 8443 under Network, save and restart. Do not forward this port on the router.

In the authenticated HA sidebar open Gilbert Collective → Family browser access (or Settings → Family browser workspace). Download the local trust certificate through this authenticated page only. Transfer it securely to the phone and trust it for this app's HTTPS address. On iPhone, install the profile and enable full trust in Settings → General → About → Certificate Trust Settings. On Android use the device certificate settings for a CA certificate if allowed. Do not bypass certificate warnings. The local signing key is discarded after issuing the server certificate. Server certificates last one year. A changed address or expired certificate requires a fresh trust setup. Remove old trust profiles once retired.

Click Open Family Workspace or Copy address. Open it in any browser on the same LAN, optionally bookmark or add it to the home screen, then create a code for each browser or device and enter it on the sign-in page. Windows/macOS users must trust the local CA through the appropriate user/system certificate store; do not bypass warnings. Existing pairings keep working. Invites expire in ten minutes and work once. Pairings last 30 days. Use distinct device names. Reissuing a code replaces the previous pairing. Revoke lost devices in HA. Paired family members can view and edit all household items and photos. Paired phones can use scoped inventory, move, registration, label and printing actions. Administrator settings and indexed paths remain restricted. Camera access and QR scans use the phone's image picker. The phone needs a connection to save. A private VPN can provide LAN access if separately configured.

## Home Assistant entities

With an HA Supervisor MQTT service and MQTT integration with discovery enabled, turn on mqtt_entities in the app configuration and restart. Search Devices for Gilbert Collective. The sensor topics contain aggregate counts, drive and scan IDs, never media or indexed paths. Inventory photos counts pictures attached to items. Scanning and Waiting for next drive are binary sensors. For phone notifications, use Last scan changing to a new scan ID as the automation trigger, ignore startup and unavailable transitions, and choose the desired Companion App notification target. Use Waiting for next drive as a status indicator. Do not unplug until Windows says the device is safe to remove.

## Computers and storage

Windows places the current computer first with expandable connected disks and saved catalogs; other computers are collapsed. The HA and paired phone Computers views show accepted scan statistics and last confirmed PC check-ins. External HD reports appear under their original scanning PC when their signed catalog has been published. They may not be physically connected now. Use the Windows app for physical indexing and file browsing. Phones do not receive file paths or file thumbnail contents. Existing inventory photos support twelve new photos per save. Windows and HA can print the existing drive label; family phones retain their restricted access. The updater is integrated into the desktop sidebar; short windows scroll the sidebar independently.

## Drive Stats Central

Totals use the latest accepted scanned volume per registered drive. Unmeasured space is unknown; duplicates across physical drives count separately. Safely Eject requires accepted and published reports and a verified external disk. Do not unplug until Windows confirms removal. Actual serial mismatches still require physical verification.

## Offline photo library and SMART diagnostics

Use Generate all thumbnails on a connected, verified healthy drive from its scanning PC. Windows decodes the photos and shares small JPEG previews over the existing authenticated Samba workspace; no original files are uploaded. Keep the original drive connected until generation finishes or is stopped. The shared library lives in /share/gilbert_collective_thumbnails, outside the inventory SQLite database; protect this private share and include it in your backup strategy as needed. HA Configuration has thumbnail_limit_gb (20) and thumbnail_reserve_gb (30). Shared previews are available in Windows File Explorer while HA is reachable; iPhone/HA archive browsing is not included yet. For SMART, install official Smartmontools on Windows (https://www.smartmontools.org/), expand a disk in Drive Studio and click Read SMART. A compatible adapter and sufficient Windows permissions are required. Self-tests are optional; recover important data before testing. Recheck SMART status after a test before ejecting. File catalog publication may continue after removal when the scan report is accepted and local index is saved.

## Inventory scanner and label reprints (0.4.6)

Open Inventory and tap Scan Barcode / QR, or Batch location scan. First scan a Location or choose a destination tote; then scan items continuously. A Location label switches destinations; for a new destination tote, tap Choose next destination before scanning it. A successful move receives a confirmation beep. Failed network requests are retained locally with their original destination and expected previous location; review conflicts, retry or discard pending after checking the inventory. Undo last move requires a confirmed preceding move. Standard linear and matrix codes can also fill the serial field during registration. Camera access requires the trusted HTTPS phone workspace; torch/zoom depend on device support. Local ZXing decoding is bundled under Apache-2.0; no external barcode service.

Old ID and legacy URL labels remain supported. New QR codes contain the ID and a short text snapshot, not a live location. Some native camera apps may require a generic QR reader for plain text. Reprint labels by category, location or outdated/untracked status. Sent means the Brother driver reported success, not proof of physical output.

## Family Requests (0.4.8)

Open **Family Requests → Manage family & locations** in the HA administrator
workspace or paired Windows workspace. Add each person's name and email, and
assign closets, rooms or totes to the responsible person. Go to the inventory
item details and press **Request**. Choose your profile once on the device, the
recipient (automatically suggested from the closest assigned storage container),
whole item or specific contents, and an optional note. The request is saved
centrally before email delivery. The recipient can acknowledge it and mark it
ready; either participant can complete or cancel it. The paired iPhone workspace
uses the same request list. This is a trusted household profile selector, not
individual authentication or a permissions system.

Configure email once in the HA add-on Configuration: request_smtp_host,
request_smtp_port (587 with STARTTLS or 465 with implicit TLS), request_smtp_from,
request_smtp_user and request_smtp_password (provider-specific credentials/app
password). No SMTP secrets go to git, Windows or iPhone. Restart the add-on after
changing these options. Requests created without mail configuration remain saved
and can be retried explicitly by an administrator. Check delivery status in
Family Requests; an uncertain delivery is never automatically resent. Check the
recipient's inbox and sender's Sent folder before retrying uncertain email.
In Home Assistant, open **Family Requests → Email diagnostics**. Run Test SMTP
connection (DNS, connection and trusted TLS), then Test authentication.
Use Send test email to the configured sender or an active household member;
the test does not create a request. Review stage-specific results and the
delivery details on each request. A message accepted by SMTP is marked sent
even if connection shutdown fails; acceptance is not proof of inbox delivery.
Existing uncertain attempts made before 0.4.11 have no detailed error history.
Email is notification only;
respond in the app. The directory, assignments, and request history live in the
HA persistent database; keep full HA add-on backups (the existing inventory-only
export does not include request history). No existing inventory or pairing
records are changed by the schema addition.

Update Home Assistant first, then Windows using Check for updates. Reopen the paired iPhone workspace. Actual SMTP delivery and client compatibility require household verification.
