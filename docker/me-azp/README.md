# Allow list for papaia Me (standalone)

Mounted read only into work-bff at `/run/papaia/security/azp` (`WORK_ME_AZP_DIR`). Inside
the papaia stack `<PAPAIA_CONFIG_DIR>/security/addon-azp/papaia-work-me` takes its place,
where the core's realm sync writes `azp-allowlist.json` for the audience `papaia-work-me`.
With `WORK_ME_ALLOWLIST_FILE=/run/papaia/security/azp/azp-allowlist.json` work-bff serves the
module API for papaia Me; without it the API is off and the workplace keeps its own settings
page. See `docs/development.md`, "Personal settings in papaia Me".
