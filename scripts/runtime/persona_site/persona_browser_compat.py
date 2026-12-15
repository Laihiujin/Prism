"""Keep official Persona profiles but share Prism's selected Chromium provider.

Installed only in the Persona process environment. No upstream files are changed;
Persona updates keep working because each new attach process reapplies this hook.
"""
from pathlib import Path
import importlib.util
import os


def executable():
    root = Path(os.environ['PRISM_APP_ROOT'])
    file = root / 'prism_backend/tools/browser_provider_registry.py'
    spec = importlib.util.spec_from_file_location('_prism_persona_browser_registry', file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.active_provider_executable('chromium')


class Delegate:
    def __init__(self, value): self.value = value
    def __getattr__(self, name): return getattr(self.value, name)


def install():
    from persona import drivers
    if getattr(drivers, '_prism_browser_hook', False): return
    original = drivers._launch_playwright_like
    def launch(factory, profile, store, headless, keep_open, extra_args=None):
        class API(Delegate):
            def launch_persistent_context(self, **kwargs):
                selected = executable()
                if selected:
                    kwargs['executable_path'] = str(selected)
                if not profile.proxy:
                    kwargs['args'] = [*kwargs.get('args', []), '--no-proxy-server', '--proxy-bypass-list=*']
                return self.value.launch_persistent_context(**kwargs)
        class Playwright(Delegate):
            @property
            def chromium(self): return API(self.value.chromium)
        class Factory(Delegate):
            def start(self): return Playwright(self.value.start())
        return original(lambda: Factory(factory()), profile, store, headless, keep_open, extra_args)
    drivers._launch_playwright_like = launch
    drivers._prism_browser_hook = True
