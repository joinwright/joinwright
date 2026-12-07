import shutil
import subprocess
import sysconfig

import pytest

from joinwright import __version__
from joinwright.cli import main


def test_no_arguments_prints_version_and_usage(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"joinwright {__version__}\n")
    assert "usage: joinwright" in out


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out == f"joinwright {__version__}\n"


def test_help_flag(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    assert "--version" in capsys.readouterr().out


def test_unknown_argument_is_an_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--no-such-flag"])
    assert exc.value.code == 2  # usage error, per design §11
    assert "unrecognized arguments" in capsys.readouterr().err


def test_console_script_is_installed() -> None:
    # Runs the installed `joinwright` script from the environment, as a user would.
    script = shutil.which("joinwright", path=sysconfig.get_path("scripts"))
    assert script is not None, "the joinwright console script is not installed"
    result = subprocess.run([script, "--version"], capture_output=True, text=True, check=False)
    assert result.returncode == 0
    assert result.stdout == f"joinwright {__version__}\n"
