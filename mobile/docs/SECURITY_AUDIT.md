# Mobile dependency security audit

Audit run: 2026-11-28 with npm 11.5.1 against the checked-in lockfile.

## Results

- Full tree: **50 moderate package findings**, 0 high, 0 critical.
- `npm audit --omit=dev`: **31 moderate package findings**, 0 high, 0 critical. This count is affected package entries, not 31 distinct advisories.
- The report contains two distinct advisories:
  - [GHSA-3g3m-2fjr-6pw4](https://github.com/advisories/GHSA-3g3m-2fjr-6pw4): Glob can continue filesystem traversal after abort. The reported paths are Jest reporters/config/runtime tooling; the finding disappears from the production-omitted audit.
  - [GHSA-g3hv-75wg-m249](https://github.com/advisories/GHSA-g3hv-75wg-m249): minimatch can incur denial of service from globparts amplification. The installed Expo fingerprint path is `@expo/fingerprint` -> `minimatch@10.2.6`; Jest tooling has additional affected minimatch paths. Expo's fingerprint package is build tooling, not application JavaScript.

The lockfile's affected helper versions are `glob@13.0.7`, `glob@10.5.0`, `minimatch@10.2.6` (under `@expo/fingerprint`), and `minimatch@9.0.9` (Jest tree). The production-omitted audit retains the minimatch exposure in the Expo fingerprint dependency path.

The npm report propagates moderate status through Expo and MapLibre direct dependency entries. The concrete vulnerable modules are glob/minimatch helpers; these are used for build/test filesystem matching and are not imported into the mobile app bundle. A hostile, pathological pattern would be needed to exercise the reported complexity issue. This limits app-user exposure but leaves developer/build-tool exposure unresolved.

## Fix compatibility

`npm audit fix --dry-run` proposed **0 additions, 0 removals, and 0 changes**. The report does not offer semver-compatible updates for the locked SDK 58 dependency tree. Its suggested Expo/Jest fixes are major downgrades (`expo@52.0.49`, `jest@29.7.0`) and conflict with Expo SDK 58 / `jest-expo` 58. The affected ranges require major upgrades for the helper modules (`glob` 14.0.2 or later; `minimatch` 11.0.1 or later), while the current Expo fingerprint package pins minimatch to `^10.2.6`. No overrides or forced downgrades were applied.

The full npm audit reports and dry-run output are preserved in `artifacts/phase12/npm-audit-*.json`. Revisit these advisories when Expo SDK 58 publishes compatible dependency updates.
