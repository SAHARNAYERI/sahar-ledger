import argparse
from pathlib import Path

from qma_moneyguard.security import decrypt_backup


def main() -> None:
    parser = argparse.ArgumentParser(description="Decrypt a Sahar Ledger backup")
    parser.add_argument("backup", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--passphrase", required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Output already exists; refusing to overwrite it")
    args.output.write_bytes(decrypt_backup(args.backup.read_bytes(), args.passphrase))
    print(f"Restored SQLite database to {args.output}")

