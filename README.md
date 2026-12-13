# The Gilbert Collective — release repository

Application code only. Inventory records, photographs, database files, API keys, printer IP settings and backup files are never included in releases.

## Home Assistant

Current baseline: 0.2.2. Uses authenticated administrator-only Home Assistant Ingress; no standalone public port. Existing local installations and repository installations have separate persistent data. **Do not uninstall or switch a populated local installation yet.** A complete migration and physical printer test are required before switching. Adding this repository to the app store does not migrate data.

Known issue: left-edge label clipping on some physical prints. Next version will address print margins. Windows standalone release is not yet available.
