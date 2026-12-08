"""The independent response DTOs also serve offline readers without FastAPI."""

import subprocess
import sys
import textwrap

import pytest


@pytest.mark.next
def test_offline_response_import_with_fastapi_unavailable():
    code = textwrap.dedent("""
        import sys
        from importlib.abc import MetaPathFinder

        class WithoutFastAPI(MetaPathFinder):
            def find_spec(self, fullname, path, target=None):
                if fullname.split('.')[0] == 'fastapi':
                    raise ModuleNotFoundError(fullname)

        sys.meta_path.insert(0, WithoutFastAPI())
        from temporal_memory_next.api.response import HealthResponse, run_response
        from temporal_memory_next.memory.models import MemoryView
        assert 'temporal_memory_next.api.routes' not in sys.modules
        assert 'temporal_memory' not in sys.modules
    """)
    subprocess.run([sys.executable, "-X", "utf8", "-c", code], check=True)
