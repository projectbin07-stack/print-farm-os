from __future__ import annotations

import socket
from pathlib import Path

import pytest

from print_farm_os import __version__
from print_farm_os.cli import build_parser, main


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"print-farm-os {__version__}"


def test_migrate_creates_the_database(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["migrate", "--data-dir", str(tmp_path)]) == 0
    assert (tmp_path / "printfarm.db").exists()
    assert "schema revision 0001" in capsys.readouterr().out


def test_discover_with_nothing_on_the_network(capsys: pytest.CaptureFixture[str]) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("0.0.0.0", 0))
        port = s.getsockname()[1]
    assert main(["discover", "--seconds", "0.3", "--port", str(port)]) == 0
    assert "No printers heard" in capsys.readouterr().out


def test_discover_reports_a_busy_port(capsys: pytest.CaptureFixture[str]) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("0.0.0.0", 0))
        port = s.getsockname()[1]
        assert main(["discover", "--seconds", "0.3", "--port", str(port)]) == 1
    assert "Another program is using it" in capsys.readouterr().err


def test_parser_defaults_are_safe() -> None:
    args = build_parser().parse_args(["serve"])
    assert args.host == "127.0.0.1" and args.port == 8787 and not args.no_connect
    demo = build_parser().parse_args(["demo"])
    assert demo.port != args.port  # the demo never shares the real server's port
    with pytest.raises(SystemExit):
        build_parser().parse_args([])
