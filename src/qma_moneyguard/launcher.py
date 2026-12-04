import io
import json
import logging
import os
import socket
import sys
import threading
import time
from decimal import Decimal
from pathlib import Path

import uvicorn

from qma_moneyguard.runtime import configure_desktop_environment, initialize_database

HOST = "127.0.0.1"
PORT = 8765


def _self_test(data_dir: Path) -> None:
    from openpyxl import Workbook
    from PIL import Image, ImageDraw, ImageFont

    from qma_moneyguard.bank_csv import parse_bank_statement
    from qma_moneyguard.importing import extract_text, parse_document

    result_path = data_dir / "self-test.json"
    result = {
        "database": "failed",
        "ocr": "failed",
        "spreadsheet": "failed",
        "assets": "failed",
    }
    try:
        initialize_database()
        result["database"] = "ok"
        image = Image.new("RGB", (900, 280), "white")
        draw = ImageDraw.Draw(image)
        font_path = Path(__file__).parent / "assets" / "DejaVuSans.ttf"
        if not font_path.is_file():
            font_path = (
                Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
                / "qma_moneyguard"
                / "assets"
                / "DejaVuSans.ttf"
            )
        font = ImageFont.truetype(str(font_path), 42)
        draw.multiline_text(
            (25, 20),
            "SAHAR LEDGER TEST\nInvoice Date 2026-09-02\nTotal CAD $125.40",
            fill="black",
            font=font,
            spacing=12,
        )
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        extraction = extract_text(buffer.getvalue(), "image/png")
        parsed = parse_document(extraction.text, "CA")
        if "SAHAR LEDGER" not in extraction.text or parsed.total != Decimal("125.40"):
            raise RuntimeError("OCR self-test result did not contain the expected fields")
        result["ocr"] = "ok"
        result["extractor"] = extraction.extractor
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.append(["Date", "Description", "Amount"])
        worksheet.append(["2026-09-02", "SAHAR LEDGER TEST", -12.5])
        spreadsheet = io.BytesIO()
        workbook.save(spreadsheet)
        bank_rows = parse_bank_statement(spreadsheet.getvalue(), "self-test.xlsx", "CA")
        if len(bank_rows) != 1 or bank_rows[0].amount != Decimal("12.5"):
            raise RuntimeError("Excel self-test did not contain the expected transaction")
        result["spreadsheet"] = "ok"
        logo_path = Path(__file__).parent / "static" / "moneyguard-logo.png"
        if not logo_path.is_file():
            logo_path = (
                Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
                / "qma_moneyguard"
                / "static"
                / "moneyguard-logo.png"
            )
        if not logo_path.is_file() or logo_path.stat().st_size < 10_000:
            raise RuntimeError("Sahar Ledger app icon is missing from the application bundle")
        result["assets"] = "ok"
        result_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        result_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
        raise


def _show_error(message: str) -> None:
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(0, message, "Sahar Ledger", 0x10)
    else:
        print(message, file=sys.stderr)


def _already_running() -> bool:
    try:
        with socket.create_connection((HOST, PORT), timeout=0.4):
            return True
    except OSError:
        return False


def _wait_until_ready(timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _already_running():
            return True
        time.sleep(0.1)
    return False


def _open_desktop_window(url: str) -> None:
    import webview

    class DesktopApi:
        @staticmethod
        def choose_backup_folder() -> str | None:
            result = webview.windows[0].create_file_dialog(webview.FOLDER_DIALOG)
            if not result:
                return None
            return str(result[0] if isinstance(result, (list, tuple)) else result)

    webview.create_window(
        "Sahar Ledger",
        url,
        width=1440,
        height=900,
        min_size=(1024, 700),
        background_color="#f2f7f4",
        confirm_close=False,
        js_api=DesktopApi(),
    )
    webview.start(debug=False)


def _create_server() -> uvicorn.Server:
    config = uvicorn.Config(
        "qma_moneyguard.main:app",
        host=HOST,
        port=PORT,
        log_level="warning",
        access_log=False,
        log_config=None,
    )
    return uvicorn.Server(config)


def main() -> None:
    url = f"http://{HOST}:{PORT}"
    data_dir = configure_desktop_environment()
    if "--self-test" in sys.argv or os.environ.get("QMA_SELF_TEST") == "1":
        _self_test(data_dir)
        return
    if _already_running():
        _open_desktop_window(url)
        return
    log_path = Path(data_dir) / "moneyguard.log"
    logging.basicConfig(
        filename=log_path,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    try:
        initialize_database()
        server = _create_server()
        server_thread = threading.Thread(
            target=server.run,
            name="qma-moneyguard-server",
            daemon=True,
        )
        server_thread.start()
        if not _wait_until_ready():
            raise RuntimeError("The local application service did not become ready")
        try:
            _open_desktop_window(url)
        finally:
            server.should_exit = True
            server_thread.join(timeout=5)
    except Exception:
        logging.exception("Sahar Ledger failed to start")
        _show_error(
            "Sahar Ledger could not start. Your data is safe.\n\n" f"Diagnostic log:\n{log_path}"
        )
        raise


if __name__ == "__main__":
    main()


