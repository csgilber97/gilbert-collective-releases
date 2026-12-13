# The Gilbert Collective — release repository

Application code only. Inventory records, photos, database files, API keys, printer IP settings and backups are not included.

## Home Assistant 0.2.3 — migration

1. From the original local app, download a fresh database backup. Keep the original app and a full HA backup. Stop making changes in the old app.
2. Update the separate GitHub installation to 0.2.3. Keep its printer IP blank until verification. Start the GitHub app and open its Web UI from its own app information page.
3. Settings > Import existing inventory. Choose your downloaded collective SQLite file (64 MiB maximum; contact your administrator for larger backups). Only a completely empty installation is accepted. The original data is never modified.
4. Compare item/photo counts and inspect existing IDs and QR payloads. Unfinished imported print jobs are marked for review, not automatically printed.
5. Stop the original app, but do not uninstall. Configure the printer IP in the GitHub app Configuration; left_margin_mm defaults to 3. Re-enter your Gemini key and model in the new app's Settings. Test AI and print one label. Verify physical margins before further printing.
6. Keep the old app stopped and preserve backups until fully satisfied. The GitHub app uses its own data directory. Never register new items in both copies. Existing QR payloads are preserved; private reserved Drive folder mappings for future drive registrations are not included in public source.

Uses authenticated administrator-only Home Assistant Ingress. No standalone public port or separate family accounts. Windows standalone release not yet available.
