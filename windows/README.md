# Windows managed desktop — 0.2.8 launcher preview

**One-time upgrade for an existing Desktop 0.2.7 development installation.** This is a Python launcher, not a standalone installer or a full Windows application download.

1. Close the desktop app and finish any active scan, save or print request.
2. Download Collective_Launcher.py (use the Raw download), then save it alongside the original 0.2.7 program files, including Gilbert_Collective.py and workspace.html.
3. Open a terminal in that folder and run `python Collective_Launcher.py`. Python and pywebview/WebView2 must already be installed.
4. From then on, use this launcher to start the desktop. The Check for updates control uses this repository. The first managed version is 0.2.8. Future releases may contain complete or compatible incremental program-file updates. Install and restart requires your approval.
5. A previous managed version can be selected after an update. This rolls back software only, not shared data. Keep the original launcher and a backup of your data.

Program files are copied into the user's local application data ManagedDesktop folder. The existing DesktopPreview scan catalogs and pairing settings are not migrated or removed. Never publish catalogs, keys or personal data here.

Release checks use HTTPS and fixed repository paths; downloaded program files are verified against SHA-256 digests from the trusted repository manifest before activation. Protect the repository and publishing account. The bootstrap validates the known original 0.2.7 files. This preview does not install new Python dependencies automatically; a release requiring new dependencies may need a separate installer. Future full releases use base: null and a complete program file list; incremental releases require the stated base.

Local updater tests do not substitute for a Windows WebView2 end-to-end test. Full HA workspace integration still requires a compatible HA update.
