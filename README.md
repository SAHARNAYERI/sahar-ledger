# Sahar Ledger

<div align="center">

![Sahar Ledger — private finance, clearer choices](assets/brand/sahar-ledger-github-banner.png)

### Private money. Clearer choices.

**A local-first personal finance workspace by Sahar Nayeri**  
Portfolio project 01 / 04 · Version 1.5.0 · Windows desktop and local API

</div>

---

Sahar Ledger helps people build a clearer picture of day-to-day finances without sending financial records to a hosted dashboard. It brings transaction tracking, document review, spending signals, cash-flow views, and tax-planning estimates into one desktop workspace that runs on the user's own computer.

It is designed for personal finances and independent work in Canada and the United States. Calculations are deterministic and inspectable; the product does not connect to banks, provide investment advice, or use remote AI.

> **Project identity:** Sahar Ledger is the public-facing name for the supplied QMA MoneyGuard 1.5.0 source. The Python import namespace, legacy Windows executable name, selected environment-variable names, and existing `%LOCALAPPDATA%\QMA MoneyGuard` data folder are retained where needed for compatibility. The application's visible name, icon, setup metadata, and portfolio materials use Sahar Ledger by Sahar Nayeri.

## Interface previews

The images are **illustrative interface previews** based on the source application's layout and feature set. They are not screenshots captured from a running installation. All names, transactions, amounts, and tax figures in them are fictional sample content.

### Financial overview

![Sahar Ledger dashboard preview with fictional sample data](assets/brand/screenshots/01-dashboard-preview.png)

### Document review

![Sahar Ledger financial inbox preview with fictional records](assets/brand/screenshots/02-inbox-preview.png)

### Spending signals and tax planning

![Sahar Ledger insights and tax planning preview with fictional values](assets/brand/screenshots/03-insights-tax-preview.png)

## What it includes

- **Financial overview:** income, spending, cash flow, category views, and safe-to-spend calculations from the records you enter or import.
- **Document inbox:** review bank statements, receipts, bills, and invoices before confirming extracted records. Supported inputs include PDF, CSV/TSV, Excel, JSON, OFX/QFX/QBO, MT940, text, and common image formats.
- **Local receipt extraction:** OCR and document parsing run on the computer. Imports are reviewed before they affect totals.
- **Transaction records:** manual and natural-language entry, categories, recurring/fixed signals, refunds, transfers, provenance, and CSV export.
- **Spending insights:** possible duplicates, subscriptions, price changes, unusual spending, category benchmarks, and month-to-month comparisons, with evidence tied to source transactions.
- **Income and tax planning:** versioned 2026 estimates for supported Canadian and U.S. rules. Canada excludes Quebec in this release; unavailable regional rules are identified instead of guessed.
- **Scenario planning:** what-if calculations, monthly statements, and estimated tax reserves.
- **Privacy and recovery:** local password lock, audit history, recycle bin, JSON export, scheduled encrypted backups, and controls for stored profile data.
- **Personalization:** appearance, layout density, typography, and chart settings stored locally.

## Privacy and security model

Sahar Ledger is a single-user, local-first desktop application. Its API binds to `127.0.0.1`; there is no cloud sync, telemetry, advertising SDK, bank-link integration, or remote AI feature in the supplied source. Imported documents and database records stay in the application data directory. Gmail-related importing uses a user-selected Google Takeout MBOX/EML export and processes that file locally.

Encrypted backup files use AES-256-GCM with a key derived from a passphrase using Scrypt. The **live SQLite database is not encrypted by the app lock**. Use Windows device encryption or BitLocker to protect the computer's data at rest, keep backups in a safe location, and review sample or imported files before sharing a project copy.

Tax and financial outputs are planning estimates, not filed returns, legal or accounting advice, investment recommendations, or a substitute for a qualified professional. The estimator omits credits, deductions, surtaxes, and individual situations; always verify amounts with current authoritative rules before relying on them.

## Architecture

```mermaid
flowchart LR
    U[Desktop user] --> W[PyWebView window]
    W --> L[Local web interface]
    L --> A[FastAPI on 127.0.0.1]
    A --> S[Domain services]
    S --> D[(SQLite on this device)]
    A --> F[Local file and OCR pipeline]
    A --> X[CSV / JSON export]
    A --> B[Encrypted backup]
```

The project separates API routes and schemas, deterministic domain services, repositories, SQLAlchemy persistence, country-specific planning rule packs, and the static interface. Alembic migrations manage schema changes. The Windows launcher applies migrations before opening the native desktop window and enforces a single running instance.

## Run from source

### Requirements

- Python **3.12 or newer**
- SQLite
- Windows, macOS, or Linux for development; the bundled desktop release targets Windows 10/11 x64

### Install

```bash
python -m venv .venv
```

Activate the virtual environment, then install the project and developer tools:

```bash
python -m pip install -e ".[dev]"
```

Initialize the local database and start the desktop app:

```bash
alembic upgrade head
sahar-ledger
```

For API and interface development, run the local service with:

```bash
uvicorn qma_moneyguard.main:app --reload --host 127.0.0.1 --port 8765
```

Then open `http://127.0.0.1:8765`. Interactive API documentation is available at `/docs`. The route prefix is `/api/v1`.

Optional fictional profile and transaction rows can be created with `qma-seed`. Review the seed command and its effects before using it alongside existing data.

## Windows installer build

The repository contains the Windows packaging configuration and build script. Build on Windows 10/11 x64 with Python 3.12 and Inno Setup 6 installed:

```powershell
.\packaging\build-windows.ps1
```

The build process creates a PyInstaller desktop executable, runs its release checks, builds the installer, and writes a SHA-256 manifest under `outputs\windows`. A successful Windows installer must be built and verified on Windows; it is not included in this source checkout.

The per-user installer needs no administrator privileges. Existing app data is kept outside the install directory so upgrades and uninstall do not silently delete financial records. The legacy app-data folder is intentionally retained to preserve access to existing user records.

## Repository map

```text
src/qma_moneyguard/             API, finance domain, persistence, local desktop launcher
src/qma_moneyguard/static/      Sahar Ledger interface and app icon artwork
src/qma_moneyguard/rulepacks/   Supported regional planning metadata
src/qma_moneyguard/taxpacks/    Versioned tax rules
src/qma_moneyguard/benchmarkpacks/ Category planning ranges
migrations/                     Database schema migrations
packaging/                      Windows executable and installer configuration
assets/brand/                   Sahar Ledger icon, banners, and UI preview images
tests/                          Automated test suite
```

The `qma_moneyguard` import path remains as a compatibility namespace in this release. User transaction files, license state, databases, exports, build artifacts, and secrets are excluded from the repository.

## License

MIT. See [LICENSE](LICENSE). Third-party libraries and bundled fonts retain their own licenses and notices.

## Credits

**Sahar Ledger** is designed and maintained by **Sahar Nayeri** as an independent software portfolio project. It continues the supplied QMA MoneyGuard 1.5.0 source under a new public product identity.
