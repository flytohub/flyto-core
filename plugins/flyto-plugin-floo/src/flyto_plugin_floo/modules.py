"""
Floo sandbox modules registration.

This file is the entry point referenced in pyproject.toml:
    [project.entry-points."flyto.modules"]
    floo = "flyto_plugin_floo.modules:register_all"

Each module runs code in an isolated Floo sandbox (a micro-VM that
attaches while a command runs) through the floo-sandbox Python SDK,
instead of in a subprocess on the flyto host. Set FLOO_API_KEY to a
Floo API key (or pass the api_key param); for a person's key, also set
FLOO_ORG_ID to the organization the sandbox acts in.
"""

import asyncio
import os
import time

from core.modules.base import BaseModule
from core.modules.registry import register_module
from core.modules.schema import compose, field
from core.modules.schema.constants import FieldGroup
from core.modules.types import EdgeType

_PORTS_IN = [
    {
        "id": "input",
        "label": "Input",
        "edge_type": EdgeType.DATA.value,
    }
]
_PORTS_OUT = [
    {
        "id": "output",
        "label": "Output",
        "event": "success",
        "color": "#10B981",
        "edge_type": EdgeType.DATA.value,
    },
    {
        "id": "error",
        "label": "Error",
        "event": "error",
        "color": "#EF4444",
        "edge_type": EdgeType.CONTROL.value,
    },
]

_CONNECTION_FIELDS = (
    field(
        "api_key",
        type="string",
        label="Floo API Key",
        description="Floo API key (defaults to the FLOO_API_KEY env var)",
        group=FieldGroup.CONNECTION,
    ),
    field(
        "app_name",
        type="string",
        label="Floo App Name",
        default="flyto-floo",
        description="Floo app the sandbox belongs to (created if missing)",
        group=FieldGroup.CONNECTION,
    ),
    field(
        "timeout",
        type="number",
        label="Timeout",
        default=60,
        min=1,
        max=3600,
        description="Sandbox lifetime / execution timeout in seconds",
        group=FieldGroup.ADVANCED,
    ),
)

_OUTPUT_SCHEMA = {
    "stdout": {
        "type": "string",
        "description": "Standard output from the sandbox",
    },
    "stderr": {
        "type": "string",
        "description": "Standard error from the sandbox",
    },
    "exit_code": {
        "type": "number",
        "description": "Process exit code (0 = success)",
    },
    "execution_time_ms": {
        "type": "number",
        "description": "Execution time in milliseconds",
    },
}


def _run_in_sandbox(*, api_key, app_name, timeout, argv, files=None):
    """Run one command in a fresh Floo sandbox and terminate it.

    Uses the floo-sandbox SDK's Modal-compatible surface:
    App.lookup, Sandbox.create, filesystem.write_text, exec, terminate.
    """
    if api_key:
        os.environ["FLOO_API_KEY"] = api_key
    elif not (os.environ.get("FLOO_API_KEY") or os.environ.get("FLOO_KEY")):
        raise ValueError(
            "Floo API key required: provide the 'api_key' param or set "
            "the FLOO_API_KEY env variable"
        )
    elif not os.environ.get("FLOO_API_KEY"):
        os.environ["FLOO_API_KEY"] = os.environ["FLOO_KEY"]

    import floo_sandbox as floo

    app = floo.App.lookup(app_name, create_if_missing=True)
    sandbox = floo.Sandbox.create(
        app=app,
        image=floo.Image.debian_slim(),
        timeout=int(timeout),
    )
    try:
        for path, content in (files or {}).items():
            sandbox.filesystem.write_text(content, path)
        start = time.monotonic()
        process = sandbox.exec(*argv)
        stdout = process.stdout.read()
        stderr = process.stderr.read()
        wait = getattr(process, "wait", None)
        exit_code = wait() if callable(wait) else getattr(process, "returncode", None)
        elapsed_ms = round((time.monotonic() - start) * 1000, 2)
        return {
            "stdout": stdout or "",
            "stderr": stderr or "",
            "exit_code": exit_code if exit_code is not None else 0,
            "execution_time_ms": elapsed_ms,
        }
    finally:
        sandbox.terminate()


class _FlooSandboxModule(BaseModule):
    """Shared params and result shape for the Floo sandbox modules."""

    def validate_params(self):
        self.api_key = self.params.get("api_key") or None
        self.app_name = self.params.get("app_name") or "flyto-floo"
        self.timeout = int(self.params.get("timeout") or 60)

    async def _execute(self, argv, files=None):
        # The floo-sandbox SDK is synchronous; keep it off the event loop.
        result = await asyncio.to_thread(
            _run_in_sandbox,
            api_key=self.api_key,
            app_name=self.app_name,
            timeout=self.timeout,
            argv=argv,
            files=files,
        )
        return {
            "__event__": "success",
            **result,
            "outputs": {"output": result},
        }


@register_module(
    module_id="floo.execute_python",
    version="0.1.0",
    category="sandbox",
    tags=["floo", "sandbox", "python", "execute", "code"],
    label="Floo Execute Python",
    label_key="modules.floo.execute_python.label",
    description="Execute Python code in an isolated Floo sandbox",
    description_key="modules.floo.execute_python.description",
    icon="Terminal",
    color="#EF4444",
    input_types=["string", "object"],
    output_types=["object"],
    can_receive_from=["*"],
    can_connect_to=["*"],
    input_ports=_PORTS_IN,
    output_ports=_PORTS_OUT,
    params_schema=compose(
        field(
            "code",
            type="string",
            label="Python Code",
            required=True,
            placeholder='print("Hello, World!")',
            format="multiline",
            description="Python code to execute in the Floo sandbox",
            group=FieldGroup.BASIC,
        ),
        *_CONNECTION_FIELDS,
    ),
    output_schema=_OUTPUT_SCHEMA,
    examples=[
        {
            "name": "Simple print",
            "params": {"code": 'print("Hello, World!")'},
        },
    ],
    author="Floo",
    license="MIT",
)
class FlooExecutePythonModule(_FlooSandboxModule):
    """Execute Python code in an isolated Floo sandbox."""

    module_name = "Floo Execute Python"
    module_description = "Runs Python code in a Floo sandbox micro-VM"

    def validate_params(self):
        super().validate_params()
        self.code = self.params.get("code", "")
        if not self.code.strip():
            raise ValueError("Missing required parameter: code")

    async def execute(self):
        return await self._execute(
            ["python3", "/tmp/flyto_floo_main.py"],
            files={"/tmp/flyto_floo_main.py": self.code},
        )


@register_module(
    module_id="floo.execute_shell",
    version="0.1.0",
    category="sandbox",
    tags=["floo", "sandbox", "shell", "execute", "command"],
    label="Floo Execute Shell",
    label_key="modules.floo.execute_shell.label",
    description="Execute a shell command in an isolated Floo sandbox",
    description_key="modules.floo.execute_shell.description",
    icon="Terminal",
    color="#EF4444",
    input_types=["string", "object"],
    output_types=["object"],
    can_receive_from=["*"],
    can_connect_to=["*"],
    input_ports=_PORTS_IN,
    output_ports=_PORTS_OUT,
    params_schema=compose(
        field(
            "command",
            type="string",
            label="Shell Command",
            required=True,
            placeholder="echo hello && uname -a",
            format="multiline",
            description="Shell command to execute in the Floo sandbox",
            group=FieldGroup.BASIC,
        ),
        *_CONNECTION_FIELDS,
    ),
    output_schema=_OUTPUT_SCHEMA,
    examples=[
        {
            "name": "Echo",
            "params": {"command": "echo hello from Floo"},
        },
    ],
    author="Floo",
    license="MIT",
)
class FlooExecuteShellModule(_FlooSandboxModule):
    """Execute a shell command in an isolated Floo sandbox."""

    module_name = "Floo Execute Shell"
    module_description = "Runs a shell command in a Floo sandbox micro-VM"

    def validate_params(self):
        super().validate_params()
        self.command = self.params.get("command", "")
        if not self.command.strip():
            raise ValueError("Missing required parameter: command")

    async def execute(self):
        return await self._execute(["sh", "-c", self.command])


def register_all():
    """
    Register all modules in this plugin.

    This function is called automatically by flyto-core when the plugin
    is discovered via entry_points. The @register_module decorator on
    each module class handles the actual registration, so this function
    just needs to ensure the module classes are imported.
    """
    # Module classes are registered via @register_module decorator above.
    # Simply importing this file is enough.
    pass
