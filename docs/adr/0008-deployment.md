# ADR-0008 Deployment
Status: accepted (Stage 9).

- **One Compose project with its own name, networks and volumes.** Only the web port is open, on `127.0.0.1`. Tailscale Serve provides HTTPS, so no certificate is handled here. Caddy serves the screens and passes `/api` on.
- **Containers run as the user who installed Stratum**, with a read-only file system, no capabilities and no privilege escalation. Database and ClamAV images need a few capabilities to start, and then drop to their own users.
- **The converter has no route to the database or the internet**, because it opens untrusted files.
- **The application's database role is not a superuser.** Backups are restored without extension comments, which only a superuser may set. `tests/install.py` found this.
- **Two worker images.** CPU work and the single GPU queue are separate, so a CUDA image is needed only with `compose.gpu.yml`.
- **Secrets are files** in a private folder, never environment variables. The files are readable inside the containers because Compose mounts them with their host permissions.
- **Restore never overwrites.** It fills a new project, so a mistake cannot destroy the original.
- **PyMuPDF stays below version 2.** From 2.0 it installs two add-ons that state no licence.
