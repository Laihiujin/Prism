import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('fixed_core_runtime', ROOT/'prism_backend/fastapi_app/core/runtime.py')
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)

class FixedRuntimeTests(unittest.TestCase):
    def test_old_auto_port_does_not_override_canonical_7000(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{},clear=True):
            p=Path(tmp)/'runtime.json';p.write_text(json.dumps({'backend_host':'127.0.0.1','backend_port':7002,'source':'discovered'}))
            with patch.object(runtime,'RUNTIME_FILE',p):
                self.assertEqual(runtime.get_backend_port(),7000)
                self.assertEqual(runtime.get_backend_url(),'http://127.0.0.1:7000')
    def test_explicit_deployment_override_is_preserved(self):
        with patch.dict(os.environ,{'PRISM_BACKEND_PORT':'7444'},clear=True):
            self.assertEqual(runtime.get_backend_port(),7444)

if __name__=='__main__':unittest.main(verbosity=2)
