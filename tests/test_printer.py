import socket
import threading

from escpos.printer import Dummy, Network, Usb

from printapi.config import Config
from printapi.printer import PrinterManager


def test_config_defaults_to_usb():
    config = Config.from_env({})
    assert config.printer_host == ""
    assert config.printer_target == "usb 04b8:0202"


def test_config_reads_network_settings():
    config = Config.from_env(
        {
            "PRINTER_HOST": " 192.168.1.50 ",
            "PRINTER_PORT": "9101",
            "PRINTER_NETWORK_TIMEOUT": "2.5",
        }
    )
    assert config.printer_host == "192.168.1.50"
    assert config.printer_port == 9101
    assert config.network_timeout == 2.5
    assert config.printer_target == "network 192.168.1.50:9101"


def test_fake_target_wins_over_host():
    assert Config(fake=True, printer_host="192.168.1.50").printer_target == "fake"


# escpos opens devices lazily, so constructing a printer touches no hardware.


def test_connect_uses_usb_without_host():
    printer = PrinterManager(Config())._connect()
    assert isinstance(printer, Usb)


def test_connect_uses_network_with_host():
    config = Config(printer_host="192.168.1.50", printer_port=9101, network_timeout=2.5)
    printer = PrinterManager(config)._connect()
    assert isinstance(printer, Network)
    assert (printer.host, printer.port, printer.timeout) == ("192.168.1.50", 9101, 2.5)


def test_connect_uses_dummy_when_fake():
    config = Config(fake=True, printer_host="192.168.1.50")
    assert isinstance(PrinterManager(config)._connect(), Dummy)


def _serve_once(listener, replies):
    """Accept one connection and answer each status query with the next reply."""
    conn, _ = listener.accept()
    with conn:
        for reply in replies:
            if not conn.recv(16):
                return
            conn.sendall(reply)


def test_status_over_network():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        # 0x12 = online, 0x12 = paper present (see escpos RT status masks).
        server = threading.Thread(
            target=_serve_once, args=(listener, [b"\x12", b"\x12"]), daemon=True
        )
        server.start()
        config = Config(printer_host="127.0.0.1", printer_port=port, network_timeout=2)
        status = PrinterManager(config).status()
        server.join(timeout=2)
    assert status == {"connected": True, "busy": False, "online": True, "paper": "ok"}


def test_status_reports_unreachable_network_printer():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    # The port is closed again, so the connect is refused immediately.
    config = Config(printer_host="127.0.0.1", printer_port=port, network_timeout=2)
    status = PrinterManager(config).status()
    assert status["connected"] is False
    assert "error" in status
