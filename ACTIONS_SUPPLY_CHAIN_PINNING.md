# GitHub Actions supply-chain pinning

All external GitHub Actions in the current workflow inventory are pinned to immutable 40-character commit SHAs. The SHAs below were resolved from the corresponding official `actions/*` repository tag refs, not copied from third-party mirrors.

| Action | Release tag retained | Verified commit |
|---|---:|---|
| `actions/checkout` | `v4` | `11d5960a326750d5838078e36cf38b85af677262` |
| `actions/checkout` | `v7` | `3d3c42e5aac5ba805825da76410c181273ba90b1` |
| `actions/setup-python` | `v5` | `a26af69be951a213d495a4c3e4e4022e16d87065` |
| `actions/setup-python` | `v7` | `6d4fd22b20465ccc0f7354476588e8df7c9ca0e0` |
| `actions/upload-artifact` | `v4` | `ea165f8d65b6e75b540449e92b4886f43607fa02` |
| `actions/upload-artifact` | `v7` | `cf430e030ddbb5b0abf93d22962f4752f3646cd9` |
| `actions/download-artifact` | `v4` | `d3f86a106a0bac45b974a628896c90dbdf5c8093` |
| `actions/download-artifact` | `v8` | `9000827ccba6bdab643e8b6fd33ac0654aef8333` |

The latest seven-pillar audit found 113 external action references across 47 workflow files: 110 were already pinned to full 40-character commit SHAs and three mutable references remained in `.github/workflows/multi_ai_review.yml`. PR #344 replaces those final three references with the verified SHAs above. After that PR is merged and the audit is rerun, the expected inventory is 113 immutable references across 47 workflow files. Preserve each action's existing major release to avoid silently combining supply-chain hardening with an action-version migration.

## Maintenance

- Keep the audit in CI; any newly introduced tag/branch reference is reported as unpinned.
- Dependabot is configured in `.github/dependabot.yml` to propose weekly GitHub Actions and Python dependency updates; review each proposed SHA/version before adoption.
- Review action updates as dependency changes: verify the official upstream repository/tag, inspect release notes and permissions, update the SHA, then run the full workflow suite.
- Keep workflow and job permissions least-privileged. Current workflow inventory already declares explicit top-level permissions; job-level scopes still require ongoing review.
- SHA pinning makes the referenced action revision immutable; it does not prove that the selected revision is benign or remove risks in transitive dependencies. Continue dependency and source review.
