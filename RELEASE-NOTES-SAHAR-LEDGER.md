# Sahar Ledger 1.5.0 — Portfolio release notes

This portfolio release gives the supplied QMA MoneyGuard 1.5.0 project a complete public-facing identity as **Sahar Ledger**, designed and maintained by **Sahar Nayeri**.

## Identity and presentation

- Replaced the in-app product title, brand label, lock screen, API documentation title, desktop window title, and release metadata with Sahar Ledger.
- Added a custom vector icon with matching application and Windows installer assets.
- Added dedicated GitHub and LinkedIn project banners.
- Added three clearly labeled UI preview images with fictional sample records.
- Rewrote the project README to document the actual feature set, local-first architecture, setup path, supported planning scope, privacy boundaries, and product limitations.
- Added the MIT license declared by the project metadata.

## Compatibility

- Preserved the `qma_moneyguard` Python import namespace and QMA-prefixed environment variables.
- Preserved the existing per-user data directory so updates do not silently strand previously stored financial records.
- Preserved legacy packaging identifiers where required for in-place upgrades; the displayed product name and publisher use Sahar Ledger and Sahar Nayeri.
- Excluded local application data, imported financial documents, and the device-specific license state from the release copy.

The original product version remains 1.5.0. This release note documents a rebrand and portfolio presentation update; it does not claim that the underlying finance engine has been independently audited.
