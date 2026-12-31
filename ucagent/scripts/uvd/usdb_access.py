"""Minimal uvmonvm-independent USDB helpers used by the UVD launcher.

Copied from the former ToffeeUT waveform reader (``toffee_ut.waveforms.usdb``)
so the UVD launch script no longer depends on the removed ToffeeUT application.
"""
from __future__ import annotations

from dataclasses import dataclass
import itertools
import os
import re
import subprocess

_UVD_ENV_KEYS = ("UVD_HOME", "UVS_HOME")
_RESOLVED_TOOLS: dict = {}


class UsdbRuntimeError(RuntimeError):
    """A UVD CLI query or report conversion failed."""


class UsdbUnavailable(UsdbRuntimeError):
    """The reader installation cannot start a query."""


@dataclass(frozen=True)
class UsdbSignal:
    """Signal identity with an unqualified base name and positive bit width."""

    full_name: str
    base_name: str
    width: int

    @property
    def native_name(self) -> str:
        """Return the CLI query path without a declared packed range suffix."""
        return re.sub(r"\[-?\d+:-?\d+\]$", "", self.full_name)


def _tool_works(candidate: str) -> bool:
    """Probe a wrapper, rejecting execution failures and missing target binaries."""
    try:
        completed = subprocess.run(
            [candidate, "--help"], capture_output=True, text=True, timeout=20,
            check=False, errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    stderr = completed.stderr or ""
    return completed.returncode == 0 or (
        completed.returncode != 127 and "No such file or directory" not in stderr
    )


def _find_tool(name: str) -> str:
    """Find a CLI only in configured installation homes, preserving operator env."""
    homes = tuple(os.environ.get(key) for key in _UVD_ENV_KEYS)
    if name == "dap" and not homes[0]:
        raise UsdbUnavailable("未配置 UVD。dap 需要 UVD_HOME，请指向 UVD 安装目录。")
    cache_key = (name, *homes)
    cached = _RESOLVED_TOOLS.get(cache_key)
    if cached is not None and os.path.isfile(cached):
        return cached
    candidates = [os.path.abspath(os.path.join(home, "bin", name)) for home in homes if home]
    for candidate in dict.fromkeys(candidates):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK) and _tool_works(candidate):
            _RESOLVED_TOOLS[cache_key] = candidate
            return candidate
    raise UsdbUnavailable(
        f"Cannot find a working '{name}' in the configured UVS/UVD installations. "
        f"Set UVS_HOME and UVD_HOME to valid installation roots. Searched: {candidates}"
    )


def _run_tool(command, *, check: bool = True, cwd=None):
    """Run one CLI in an optional working directory and report query failures."""
    try:
        completed = subprocess.run(
            command, capture_output=True, text=True, timeout=120, check=False,
            errors="replace", cwd=cwd,
        )
    except OSError as error:
        raise UsdbUnavailable(f"Cannot execute {command[0]}: {error}") from error
    except subprocess.TimeoutExpired as error:
        raise UsdbUnavailable(f"{command[0]} timed out after 120s") from error
    output = (completed.stdout or "") + (completed.stderr or "")
    if check and completed.returncode != 0:
        detail = output.strip().splitlines()
        message = detail[-1] if detail else f"exit code {completed.returncode}"
        raise UsdbRuntimeError(f"{command[0]} query failed: {message}")
    return completed.returncode, output


_DIM_TOKEN = re.compile(r"\s([PU]):((?:\[-?\d+:-?\d+\])+)\s*$")


def _parse_hier(output: str) -> dict:
    """Parse Var rows, preserving escaped names and expanding unpacked dimensions."""
    signals = {}
    for line in output.splitlines():
        if not line.startswith("Var:"):
            continue
        rest = line[len("Var:"):]
        bits_pos = rest.find(" Bits:")
        if bits_pos < 0:
            raise UsdbRuntimeError(f"usdbaccess --hier omitted Bits for: {rest.strip()}")
        fields, bits_text = rest[:bits_pos], rest[bits_pos:]
        bits = re.search(r"Bits:(\d+)", bits_text)
        if bits is None or int(bits.group(1)) <= 0:
            raise UsdbRuntimeError(f"usdbaccess reported an invalid Bits field: {rest.strip()}")
        # Real-valued variables cannot participate in digital four-state mapping.
        if re.search(r"\bType:Real(?:\s|$)", bits_text):
            continue
        width = int(bits.group(1))
        unpacked = []
        packed = None
        remainder = fields
        while (token := _DIM_TOKEN.search(remainder)) is not None:
            dims = [(int(a), int(b)) for a, b in re.findall(r"\[(-?\d+):(-?\d+)\]", token.group(2))]
            if token.group(1) == "P" and packed is None:
                packed = dims
            elif token.group(1) == "U":
                unpacked.append(dims)
            else:
                raise UsdbRuntimeError(f"Duplicate packed dimensions: {rest.strip()}")
            remainder = remainder[:token.start()]
        name = remainder.strip()
        if not name:
            raise UsdbRuntimeError("usdbaccess --hier 返回了空变量名。")
        unpacked.reverse()
        if unpacked:
            dimensions = [range(min(a, b), max(a, b) + 1) for dims in unpacked for a, b in dims]
            total = 1
            for dimension in dimensions:
                total *= len(dimension)
            if total > 100000:
                raise UsdbRuntimeError(f"Unpacked dimensions of {name} exceed the 100000-element limit")
            names = [name + "".join(f"[{i}]" for i in indices) for indices in itertools.product(*dimensions)]
        elif packed and len(packed) == 1:
            names = [f"{name}[{packed[0][0]}:{packed[0][1]}]"]
        else:
            names = [name]
        for query_name in names:
            if query_name in signals:
                raise UsdbRuntimeError(f"Duplicate digital signal path: {query_name}")
            base = re.sub(r"(\[[^\]]*\])*$", "", query_name).rsplit(".", 1)[-1]
            signals[query_name] = UsdbSignal(query_name, base, width)
    return signals