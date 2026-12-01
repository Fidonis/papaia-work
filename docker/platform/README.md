# Platform services catalogue (standalone)

Mounted read only into work-bff at `/etc/papaia-work/platform` (`WORK_PLATFORM_DIR`).
Inside the papaia stack `<PAPAIA_CONFIG_DIR>/platform` takes its place, where
`papaia-ctl` renders `services.json` (`papaia.platform-services/1`). Standalone, put a
`services.json` here; without one, papaia-work offers only the servers an administrator
adds. See `docs/mcp-servers.md` §7.

The catalogue's `branding` names the installation in the frame. Its logo is the file
`brand-logo` (PNG or SVG without script, at most 512 KiB) next to `services.json`;
work-bff serves it at `/_kit/brand/logo` only while its SHA-256 equals
`branding.logo_sha256`.
