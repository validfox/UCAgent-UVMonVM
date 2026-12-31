"""SSH command construction tests (tcsh -c wrapper, independent of the login shell)."""
import pytest

from ucagent.core.remote.ssh import RemoteError, build_ssh_command, tcsh_quote


def test_ssh_command_wraps_script_in_explicit_tcsh():
    argv = build_ssh_command({"host": "felix@192.168.49.128", "connect_timeout": 9}, 'echo "hello"')
    assert argv[0] == "ssh"
    assert "BatchMode=yes" in argv and "ConnectTimeout=9" in argv
    assert argv[-2] == "felix@192.168.49.128"
    assert argv[-1] == "tcsh -c 'echo \"hello\"'"


def test_ssh_command_uses_configured_shell_and_escapes_single_quotes():
    argv = build_ssh_command({"host": "u@h", "shell": "/bin/tcsh"}, "echo 'a b'")
    assert argv[-1] == "/bin/tcsh -c 'echo '\\''a b'\\'''"


def test_ssh_command_load_bashrc_wraps_bash_interactive():
    argv = build_ssh_command({"host": "u@h", "load_bashrc": True}, "echo hi")
    command = argv[-1]
    assert command.startswith("bash -ic ")
    assert "exec tcsh -c" in command and "echo hi" in command


def test_ssh_command_rejects_empty_host_and_bad_shell():
    with pytest.raises(RemoteError):
        build_ssh_command({"host": ""}, "x")
    with pytest.raises(RemoteError):
        build_ssh_command({"host": "u@h", "shell": "tcsh -i"}, "x")


def test_tcsh_quote_escapes_literal_path():
    quoted = tcsh_quote('C:/a b/$x/`y`/"z"')
    assert quoted.startswith('"') and quoted.endswith('"')
    assert "\\$x" in quoted and "\\`y\\`" in quoted and '\\"z\\"' in quoted
    with pytest.raises(ValueError):
        tcsh_quote("line\nbreak")